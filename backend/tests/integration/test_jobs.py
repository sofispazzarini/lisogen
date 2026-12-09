"""Tareas programadas: Orden del Día, cierre de jornada, recordatorios, despacho de mails y FedEx."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.domain.enums import (
    CanalNotif,
    ConceptoMov,
    EstadoEstudio,
    EstadoLote,
    EstadoMail,
    EstadoTurno,
    OrigenGen,
    RolUsuario,
    ServicioExterno,
    TipoArchivo,
)
from app.domain.errores import ErrorNegocio
from app.domain.reglas import TZ_AR
from app.integrations import mock
from app.integrations.infra import MailMemoria, MailSmtp
from app.integrations.mail_api import ErrorMailApi, MailApi
from app.integrations.ports import EstadoRetiroFedex
from app.integrations.registro import Adaptadores, Integraciones
from app.jobs import tareas
from app.jobs.scheduler import PROGRAMACION, crear_scheduler
from app.models import (
    Archivo,
    CentroExtraccion,
    Estudio,
    EstudioGen,
    Feriado,
    Gen,
    IntegracionLog,
    Lote,
    MovimientoFinanciero,
    Muestra,
    Notificacion,
    ObraSocial,
    OrdenDelDia,
    Paciente,
    Turno,
    Usuario,
)
from app.schemas.roles import TurnoEntrada
from app.services import finanzas, turnos
from app.services.comun import ahora, notificar
from app.services.extracciones import registrar_extraccion
from tests import factories, flujos


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


@pytest.fixture
def ints(session: AsyncSession, adaptadores: Adaptadores) -> Integraciones:
    return Integraciones(session, adaptadores)


async def _con_turno(
    session: AsyncSession,
    ints: Integraciones,
    demo: dict[RolUsuario, Usuario],
    hora: int = 10,
    *,
    inicio: datetime | None = None,
    cobertura_total: bool = False,
) -> tuple[Estudio, Turno]:
    """Estudio pagado con un Turno reservado para el próximo día hábil, por los servicios reales."""
    medico, admin = demo[RolUsuario.MEDICO_TRATANTE], demo[RolUsuario.ADMINISTRATIVO]
    os_id = None
    if cobertura_total:
        os_id = await session.scalar(select(ObraSocial.id).where(ObraSocial.codigo_externo == "IOMA"))
        assert os_id is not None
    p = await factories.paciente(session, medico, obra_social_id=os_id)
    cuenta = await session.get(Usuario, p.usuario_id)
    assert cuenta is not None
    estudio = await factories.estudio(session, p, medico)
    gla = await session.scalar(select(Gen).where(Gen.simbolo == "GLA"))
    assert gla is not None
    session.add(EstudioGen(estudio_id=estudio.id, gen_id=gla.id, origen=OrigenGen.API_PATOLOGIA))
    await finanzas.emitir_presupuesto(session, ints, admin, estudio)
    if cobertura_total:
        await finanzas.registrar_autorizacion(session, ints, admin, estudio)
        assert estudio.estado == EstadoEstudio.AUTORIZADO
    else:
        await finanzas.pagar(session, cuenta, estudio)
    centro = await session.scalar(select(CentroExtraccion.id).order_by(CentroExtraccion.id).limit(1))
    assert centro is not None
    if inicio is None:
        dia = await flujos.proximo_dia_habil(session, 7)
        inicio = datetime(dia.year, dia.month, dia.day, hora, 0, tzinfo=TZ_AR)
    salida = await turnos.sacar_turno(
        session, ints, cuenta, TurnoEntrada(estudio_id=estudio.id, centro_id=centro, inicio=inicio)
    )
    turno = await session.get(Turno, salida.id)
    assert turno is not None
    return estudio, turno


async def _vencer(session: AsyncSession, turno: Turno, dias: int = 60) -> None:
    await session.execute(
        text("UPDATE turno SET inicio = inicio - make_interval(days => :d) WHERE id = :id"),
        {"d": dias, "id": turno.id},
    )
    await session.refresh(turno)


# --- Orden del Día ----------------------------------------------------------------------------


async def test_orden_del_dia(
    session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    await factories.estudio_en(
        session, await factories.paciente(session, medico), medico, EstadoEstudio.LISTO_PARA_RETIRAR
    )
    dia = await flujos.proximo_dia_habil(session)
    assert await tareas.generar_ordenes_del_dia(session, ints, dia) == 1
    assert await tareas.generar_ordenes_del_dia(session, ints, dia) == 0  # no se regenera
    feriado = await flujos.proximo_dia_habil(session, (dia - ahora().date()).days + 1)
    session.add(Feriado(fecha=feriado, descripcion="Feriado de prueba"))
    await session.flush()
    assert await tareas.generar_ordenes_del_dia(session, ints, feriado) == 0
    assert await session.scalar(select(func.count()).select_from(OrdenDelDia)) == 1


# --- Cierre de jornada ------------------------------------------------------------------------


async def test_cierre_de_jornada_marca_ausentes(
    session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    vencido, turno_vencido = await _con_turno(session, ints, demo, hora=9)
    futuro, turno_futuro = await _con_turno(session, ints, demo, hora=10)
    con_muestra, turno_con_muestra = await _con_turno(session, ints, demo, hora=11)
    await registrar_extraccion(session, turno_con_muestra.id, Decimal("4"))
    await _vencer(session, turno_vencido)
    await _vencer(session, turno_con_muestra)

    assert await tareas.cierre_de_jornada(session, ints) == 1
    await session.refresh(turno_vencido)
    await session.refresh(turno_futuro)
    assert turno_vencido.estado == EstadoTurno.AUSENTE
    assert turno_futuro.estado == EstadoTurno.RESERVADO
    assert vencido.estado == EstadoEstudio.PAGADO and vencido.inasistencias == 1
    assert futuro.estado == EstadoEstudio.TURNO_SACADO
    assert con_muestra.estado == EstadoEstudio.LISTO_PARA_RETIRAR
    assert await tareas.cierre_de_jornada(session, ints) == 0


# --- Recordatorios ----------------------------------------------------------------------------


async def test_recordatorio_del_dia_anterior(
    session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session.add_all([
        Feriado(fecha=date(2026, 10, 22), descripcion="Feriado ficticio"),
        Feriado(fecha=date(2026, 10, 23), descripcion="Feriado ficticio"),
    ])
    reserva = datetime(2026, 10, 21, 8, tzinfo=TZ_AR)
    monkeypatch.setattr(turnos, "ahora", lambda: reserva)
    monkeypatch.setattr(tareas, "ahora", lambda: reserva)
    estudio, turno = await _con_turno(session, ints, demo, inicio=datetime(2026, 10, 26, 10, tzinfo=TZ_AR))
    assert turno.recordatorio_at == reserva + timedelta(hours=1)
    assert await tareas.enviar_recordatorios(session, ints) == 0  # todavía no es el momento

    monkeypatch.setattr(tareas, "ahora", lambda: reserva + timedelta(hours=1))
    assert await tareas.enviar_recordatorios(session, ints) == 1
    assert await tareas.enviar_recordatorios(session, ints) == 0  # no se repite
    aviso = await session.scalar(
        select(Notificacion).where(
            Notificacion.estudio_id == estudio.id,
            Notificacion.asunto.startswith("Recordatorio"),
            Notificacion.canal == CanalNotif.MAIL,
        )
    )
    assert aviso is not None and estudio.codigo in aviso.cuerpo
    assert aviso.turno_id == turno.id


@pytest.mark.parametrize(("minuto", "cobertura_total"), [(0, False), (30, True)])
async def test_reserva_tardia_cancelacion_y_nuevo_recordatorio(
    session: AsyncSession,
    ints: Integraciones,
    mails: MailMemoria,
    demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
    minuto: int,
    cobertura_total: bool,
) -> None:
    viernes = datetime(2026, 10, 23, 9, minuto, tzinfo=TZ_AR)
    lunes = datetime(2026, 10, 26, 10, tzinfo=TZ_AR)
    monkeypatch.setattr(turnos, "ahora", lambda: viernes)
    monkeypatch.setattr(tareas, "ahora", lambda: viernes)
    estudio, primero = await _con_turno(
        session, ints, demo, inicio=lunes, cobertura_total=cobertura_total
    )
    assert primero.recordatorio_at is None
    assert await tareas.enviar_recordatorios(session, ints) == 0
    mail = await session.scalar(select(Notificacion).where(
        Notificacion.turno_id == primero.id, Notificacion.canal == CanalNotif.MAIL,
    ))
    assert mail is not None
    assert "5 inasistencias" in mail.cuerpo and "vuelve a Por Pagar" in mail.cuerpo
    assert "ese pago se anula" in mail.cuerpo and "cobertura total" in mail.cuerpo
    paciente = await session.get(Paciente, estudio.paciente_id)
    assert paciente is not None
    cuenta = await session.get(Usuario, paciente.usuario_id)
    assert cuenta is not None

    await turnos.cancelar_turno(session, cuenta, primero.id)
    nuevo = await turnos.sacar_turno(
        session, ints, cuenta,
        TurnoEntrada(estudio_id=estudio.id, centro_id=primero.centro_id, inicio=lunes + timedelta(hours=1)),
    )
    assert nuevo.id != primero.id
    assert await tareas.enviar_recordatorios(session, ints) == 0
    assert list(await session.scalars(
        select(Notificacion.canal).where(Notificacion.turno_id == primero.id)
    )) == [CanalNotif.APP]
    await tareas.despachar_mails(session, ints)
    recordatorios = [m.asunto for m in mails.enviados if m.asunto.startswith("Recordatorio:")]
    assert recordatorios == ["Recordatorio: Turno de extracción el 26/10 a las 11:00"]


async def test_quinta_inasistencia_con_cobertura_total(
    session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    estudio, turno = await _con_turno(session, ints, demo, cobertura_total=True)
    estudio.inasistencias = 4
    await _vencer(session, turno)
    assert await turnos.registrar_inasistencia(session, turno) == EstadoEstudio.POR_PAGAR
    perdida = await session.scalar(select(MovimientoFinanciero).where(
        MovimientoFinanciero.estudio_id == estudio.id,
        MovimientoFinanciero.concepto == ConceptoMov.PERDIDA_POR_INASISTENCIAS,
    ))
    assert perdida is not None and perdida.monto_usd == 0 and perdida.pago_id is None


# --- Bandeja de salida de mails ---------------------------------------------------------------


async def test_despachar_mails_pendientes(
    session: AsyncSession, ints: Integraciones, mails: MailMemoria, demo: dict[RolUsuario, Usuario]
) -> None:
    admin = demo[RolUsuario.ADMINISTRATIVO]
    await notificar(session, admin.id, "Asunto 1", "Cuerpo 1")
    await notificar(session, admin.id, "Asunto 2", "Cuerpo 2")
    await session.flush()

    assert await tareas.despachar_mails(session, ints) == 2
    assert [(m.destinatario, m.asunto) for m in mails.enviados] == [
        ("administrativo@lisogen-demo.com.ar", "Asunto 1"),
        ("administrativo@lisogen-demo.com.ar", "Asunto 2"),
    ]
    pendientes = await session.scalar(
        select(func.count())
        .select_from(Notificacion)
        .where(Notificacion.canal == CanalNotif.MAIL, Notificacion.enviada_at.is_(None))
    )
    assert pendientes == 0
    assert await tareas.despachar_mails(session, ints) == 0
    logs = list(
        await session.scalars(select(IntegracionLog).where(IntegracionLog.servicio == ServicioExterno.MAIL))
    )
    assert len(logs) == 2 and all("administrativo@" not in str(lg.request) for lg in logs)


async def test_mail_que_falla_queda_pendiente(
    session: AsyncSession, adaptadores: Adaptadores, demo: dict[RolUsuario, Usuario]
) -> None:
    class MailCaido:
        async def enviar(
            self, *, destinatario: str, asunto: str, cuerpo: str, clave: str | None = None
        ) -> None:
            raise ConnectionError("SMTP caído")

    adaptadores.mail = MailCaido()
    ints = Integraciones(session, adaptadores)
    await notificar(session, demo[RolUsuario.ADMINISTRATIVO].id, "Asunto", "Cuerpo")
    await session.flush()
    assert await tareas.despachar_mails(session, ints) == 0
    log = await session.scalar(select(IntegracionLog).where(IntegracionLog.servicio == ServicioExterno.MAIL))
    assert (
        log is not None
        and not log.ok
        and log.http_status == 502
        and log.response == {"error": "ConnectionError"}
    )
    pendiente = await session.scalar(select(Notificacion).where(Notificacion.canal == CanalNotif.MAIL))
    assert pendiente is not None and pendiente.enviada_at is None
    assert pendiente.mail_estado == EstadoMail.PENDIENTE


class CorreoApiSimulado(MailApi):
    aviso_id = "696a0cfc-4925-4ee1-8426-41eb5040a0ea"

    def __init__(self) -> None:
        super().__init__(Settings(mail_api_url="https://correo.test", mail_api_key="prueba"))
        self.altas: list[tuple[str | None, dict[str, Any] | None]] = []
        self.consultas: list[str] = []
        self.error_alta: ErrorMailApi | None = None
        self.respuesta_estado: dict[str, Any] | ErrorMailApi = {"estado": "recibido"}

    def _llamar(
        self, metodo: str, ruta: str, *, clave: str | None = None, cuerpo: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if metodo == "POST":
            self.altas.append((clave, cuerpo))
            if self.error_alta is not None:
                raise self.error_alta
            return {"id": self.aviso_id}
        self.consultas.append(ruta)
        if isinstance(self.respuesta_estado, ErrorMailApi):
            raise self.respuesta_estado
        return self.respuesta_estado


@pytest.mark.parametrize(
    ("remoto", "esperado"), [("enviado", EstadoMail.ENVIADO), ("fallido", EstadoMail.FALLIDO)],
)
async def test_mail_aceptado_consulta_y_reintenta_sin_reenviar(
    session: AsyncSession, adaptadores: Adaptadores, demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch, remoto: str, esperado: EstadoMail,
) -> None:
    api = CorreoApiSimulado()
    adaptadores.mail = api
    ints = Integraciones(session, adaptadores)
    momento = ahora()
    monkeypatch.setattr(tareas, "ahora", lambda: momento)
    await notificar(session, demo[RolUsuario.PACIENTE].id, "Estudio listo", "Podés consultar el resultado.")
    assert await tareas.despachar_mails(session, ints) == 1
    aviso = await session.scalar(select(Notificacion).where(Notificacion.canal == CanalNotif.MAIL))
    assert aviso is not None and aviso.mail_aviso_id == api.aviso_id
    assert aviso.mail_estado == EstadoMail.ENCOLADO and aviso.enviada_at is None
    assert await tareas.consultar_estado_mails(session, ints) == 0
    assert api.consultas == []

    momento += timedelta(minutes=1)
    api.respuesta_estado = ErrorMailApi("API caída")
    assert await tareas.consultar_estado_mails(session, ints) == 0
    assert aviso.mail_estado == EstadoMail.ENCOLADO and aviso.mail_aviso_id == api.aviso_id
    assert await tareas.despachar_mails(session, ints) == 0 and len(api.altas) == 1
    assert await tareas.consultar_estado_mails(session, ints) == 0  # respeta el intervalo tras el fallo
    assert len(api.consultas) == 1

    momento += timedelta(minutes=1)
    destinatario = demo[RolUsuario.PACIENTE].email
    api.respuesta_estado = {
        "estado": "pendiente",
        "envios": [
            {"destino": destinatario, "estado": "pendiente", "ultimo_error": "Gmail sin autorización"},
        ],
    }
    assert await tareas.consultar_estado_mails(session, ints) == 0
    assert aviso.mail_estado == EstadoMail.ENCOLADO and aviso.enviada_at is None
    enviado = momento
    momento += timedelta(minutes=1)
    api.respuesta_estado = {
        "estado": remoto,
        "envios": [{"destino": destinatario, "estado": remoto, "enviado_en": enviado.isoformat()}],
    }
    assert await tareas.consultar_estado_mails(session, ints) == 1
    assert aviso.mail_estado == esperado and aviso.mail_consultar_at is None
    assert aviso.enviada_at == (enviado if esperado == EstadoMail.ENVIADO else None)
    assert api.consultas == [f"/avisos/{api.aviso_id}"] * 3
    assert await tareas.consultar_estado_mails(session, ints) == 0


async def test_mail_respuesta_perdida_conserva_clave_y_destinatario(
    session: AsyncSession, adaptadores: Adaptadores, demo: dict[RolUsuario, Usuario],
) -> None:
    api = CorreoApiSimulado()
    api.error_alta = ErrorMailApi("Respuesta perdida")
    adaptadores.mail = api
    ints = Integraciones(session, adaptadores)
    usuario = demo[RolUsuario.PACIENTE]
    await notificar(session, usuario.id, "Resultado", "Hay un aviso disponible.")
    assert await tareas.despachar_mails(session, ints) == 0
    usuario.email = "distinto@example.test"
    api.error_alta = None
    assert await tareas.despachar_mails(session, ints) == 1
    assert len(api.altas) == 2 and api.altas[0] == api.altas[1]
    clave, cuerpo = api.altas[0]
    assert cuerpo is not None and clave == cuerpo["referencia"]
    assert cuerpo["destinatarios"][0]["destino"] == "paciente@lisogen-demo.com.ar"


async def test_mail_rechazado_definitivamente_queda_fallido(
    session: AsyncSession, adaptadores: Adaptadores, demo: dict[RolUsuario, Usuario],
) -> None:
    api = CorreoApiSimulado()
    api.error_alta = ErrorMailApi("Rechazo de la API", permanente=True)
    adaptadores.mail = api
    ints = Integraciones(session, adaptadores)
    await notificar(session, demo[RolUsuario.PACIENTE].id, "Resultado", "Cuerpo.")
    assert await tareas.despachar_mails(session, ints) == 1
    aviso = await session.scalar(select(Notificacion).where(Notificacion.canal == CanalNotif.MAIL))
    assert aviso is not None and aviso.mail_estado == EstadoMail.FALLIDO
    assert aviso.enviada_at is None and aviso.mail_aviso_id is None
    assert await tareas.despachar_mails(session, ints) == 0 and len(api.altas) == 1


async def test_mail_smtp_confirma_envio_sin_id_ni_consulta(
    session: AsyncSession, adaptadores: Adaptadores, demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mensajes = []

    async def smtp_simulado(mensaje: Any, **kwargs: Any) -> None:
        mensajes.append(mensaje)

    monkeypatch.setattr("app.integrations.infra.aiosmtplib.send", smtp_simulado)
    adaptadores.mail = MailSmtp(get_settings())
    ints = Integraciones(session, adaptadores)
    await notificar(session, demo[RolUsuario.PACIENTE].id, "Resultado", "Cuerpo.")
    assert await tareas.despachar_mails(session, ints) == 1
    assert len(mensajes) == 1 and mensajes[0]["Subject"] == "Resultado"
    aviso = await session.scalar(select(Notificacion).where(Notificacion.canal == CanalNotif.MAIL))
    assert aviso is not None and aviso.mail_estado == EstadoMail.ENVIADO
    assert aviso.enviada_at is not None and aviso.mail_aviso_id is None
    assert await tareas.consultar_estado_mails(session, ints) == 0


async def test_cancelar_turno_conserva_el_mail_ya_encolado_en_la_api(
    session: AsyncSession, adaptadores: Adaptadores, demo: dict[RolUsuario, Usuario],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    viernes = datetime(2026, 10, 23, 10, tzinfo=TZ_AR)
    monkeypatch.setattr(turnos, "ahora", lambda: viernes)
    adaptadores.mail = CorreoApiSimulado()
    ints = Integraciones(session, adaptadores)
    estudio, turno = await _con_turno(session, ints, demo, inicio=datetime(2026, 10, 26, 10, tzinfo=TZ_AR))
    await tareas.despachar_mails(session, ints)
    paciente = await session.get(Paciente, estudio.paciente_id)
    assert paciente is not None
    cuenta = await session.get(Usuario, paciente.usuario_id)
    assert cuenta is not None
    await turnos.cancelar_turno(session, cuenta, turno.id)
    aviso = await session.scalar(select(Notificacion).where(
        Notificacion.turno_id == turno.id, Notificacion.canal == CanalNotif.MAIL,
    ))
    assert aviso is not None and aviso.mail_estado == EstadoMail.ENCOLADO


# --- FedEx (mock) -----------------------------------------------------------------------------


async def test_fedex_mock_confirma_retiros_vencidos(
    session: AsyncSession, ints: Integraciones, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    estudio = await factories.estudio_en(
        session, await factories.paciente(session, medico), medico, EstadoEstudio.EN_ESPERA_RETIRO
    )
    archivo = Archivo(
        tipo=TipoArchivo.AUTORIZACION_MINISTERIO_PDF,
        nombre="a.pdf",
        mime="application/pdf",
        tamano_bytes=1,
        storage_key="x/fedex-test",
        sha256="0" * 64,
    )
    session.add(archivo)
    await session.flush()
    lote = Lote(
        codigo="LOTE-TEST-FEDEX",
        estado=EstadoLote.EN_ESPERA_RETIRO,
        sellado_at=ahora(),
        autorizacion_ministerio_id=archivo.id,
        retiro_programado_at=ahora() + timedelta(hours=2),
    )
    session.add(lote)
    await session.flush()
    await session.execute(update(Muestra).where(Muestra.estudio_id == estudio.id).values(lote_id=lote.id))

    assert await tareas.simular_fedex(session, ints) == 0  # todavía no es la hora
    lote.retiro_programado_at = ahora() - timedelta(minutes=1)
    await session.flush()
    assert await tareas.simular_fedex(session, ints) == 1
    await session.refresh(lote)
    assert lote.estado == EstadoLote.EN_VIAJE_COREA
    assert estudio.estado == EstadoEstudio.EN_VIAJE_COREA


# --- FedEx (API real) -------------------------------------------------------------------------


class FedexFalso(mock.FedexMock):
    def __init__(self, estados: dict[str, EstadoRetiroFedex | Exception]) -> None:
        self.estados = estados
        self.consultados: list[str] = []

    async def consultar_retiro(self, *, retiro_id: str) -> EstadoRetiroFedex:
        self.consultados.append(retiro_id)
        estado = self.estados[retiro_id]
        if isinstance(estado, Exception):
            raise estado
        return estado


async def _lote_con_retiro(
    session: AsyncSession,
    demo: dict[RolUsuario, Usuario],
    retiro_id: str,
    programado_at: datetime,
) -> tuple[Lote, Estudio]:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    estudio = await factories.estudio_en(
        session, await factories.paciente(session, medico), medico, EstadoEstudio.EN_ESPERA_RETIRO
    )
    archivo = Archivo(
        tipo=TipoArchivo.AUTORIZACION_MINISTERIO_PDF,
        nombre="a.pdf",
        mime="application/pdf",
        tamano_bytes=1,
        storage_key=f"x/{retiro_id}",
        sha256="0" * 64,
    )
    session.add(archivo)
    await session.flush()
    lote = Lote(
        codigo=f"LOTE-{retiro_id}",
        estado=EstadoLote.EN_ESPERA_RETIRO,
        sellado_at=ahora(),
        autorizacion_ministerio_id=archivo.id,
        retiro_programado_at=programado_at,
        fedex_retiro_id=retiro_id,
    )
    session.add(lote)
    await session.flush()
    await session.execute(update(Muestra).where(Muestra.estudio_id == estudio.id).values(lote_id=lote.id))
    return lote, estudio


async def test_consulta_de_retiros_reales(session: AsyncSession, demo: dict[RolUsuario, Usuario]) -> None:
    pasado = ahora() - timedelta(minutes=1)
    retirado, estudio = await _lote_con_retiro(session, demo, "retirado", pasado)
    programado, _ = await _lote_con_retiro(session, demo, "programado", pasado)
    con_error, _ = await _lote_con_retiro(session, demo, "con-error", pasado)
    futuro, _ = await _lote_con_retiro(session, demo, "futuro", ahora() + timedelta(hours=2))
    falso = FedexFalso(
        {
            "con-error": ErrorNegocio("FEDEX_NO_DISPONIBLE", "caída", 502),
            "programado": "PROGRAMADO",
            "retirado": "RETIRADO",
        }
    )
    adaptadores = Adaptadores(get_settings())
    adaptadores.fedex = falso

    assert await tareas.consultar_retiros_fedex(session, Integraciones(session, adaptadores)) == 1

    assert set(falso.consultados) == {"retirado", "programado", "con-error"}  # el futuro no se consulta
    for lote in (retirado, programado, con_error, futuro):
        await session.refresh(lote)
    assert retirado.estado == EstadoLote.EN_VIAJE_COREA and retirado.fedex_confirmado_at is not None
    assert estudio.estado == EstadoEstudio.EN_VIAJE_COREA
    for lote in (programado, con_error, futuro):
        assert lote.estado == EstadoLote.EN_ESPERA_RETIRO


# --- Programación -----------------------------------------------------------------------------


def test_programacion_del_scheduler() -> None:
    scheduler = crear_scheduler()
    assert {j.id for j in scheduler.get_jobs()} == set(tareas.TAREAS) == set(PROGRAMACION)
    orden = PROGRAMACION["orden_del_dia"]
    assert isinstance(orden, CronTrigger)
    campos = {f.name: str(f) for f in orden.fields}
    assert (campos["hour"], campos["minute"], campos["day_of_week"]) == ("6", "0", "mon-fri")
    assert str(orden.timezone) == "America/Argentina/Buenos_Aires"
