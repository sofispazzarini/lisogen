"""Tareas programadas. Cada una recibe sesión e integraciones (así se prueban contra Postgres) y devuelve
cuántos elementos procesó. `ejecutar` las corre en su propia transacción para el scheduler y la CLI."""

import logging
from collections.abc import Awaitable, Callable
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import security
from app.config import get_settings
from app.domain.enums import EstadoLote, EstadoMail, EstadoTurno
from app.domain.errores import ErrorNegocio
from app.integrations.mail_api import ErrorMailApi, interpretar_entrega
from app.integrations.registro import Integraciones, get_adaptadores
from app.models import CentroExtraccion, Estudio, Lote, Muestra, Notificacion, Paciente, Turno
from app.services import logistica, lotes, reevaluaciones, turnos
from app.services.comun import ahora

log = logging.getLogger("lisogen.jobs")
INTERVALO_ESTADO_MAIL = timedelta(minutes=1)

Tarea = Callable[[AsyncSession, Integraciones], Awaitable[int]]


async def generar_ordenes_del_dia(
    session: AsyncSession, ints: Integraciones, fecha: date | None = None
) -> int:
    """06:00 L–V (E23): una Orden del Día por Transportista; en feriados no se genera."""
    return len(await logistica.generar_ordenes_del_dia(session, ints, fecha or logistica.hoy()))


async def cierre_de_jornada(session: AsyncSession, ints: Integraciones) -> int:
    """Turnos RESERVADO vencidos y sin Muestra → AUSENTE e inasistencia (E11, SUPUESTO S12)."""
    vencidos = list(
        await session.scalars(
            select(Turno)
            .where(
                Turno.estado == EstadoTurno.RESERVADO,
                Turno.inicio < ahora(),
                ~select(Muestra.id).where(Muestra.turno_id == Turno.id).exists(),
            )
            .order_by(Turno.inicio)
            .with_for_update(skip_locked=True)
        )
    )
    procesados = 0
    for turno in vencidos:
        try:
            async with session.begin_nested():
                await turnos.registrar_inasistencia(session, turno)
            procesados += 1
        except (
            ErrorNegocio
        ) as e:  # p. ej. el Estudio cambió mientras tanto: se reintenta en el próximo cierre
            log.warning("No se registró la inasistencia del Turno %s: %s", turno.id, e.code)
    return procesados


async def enviar_recordatorios(session: AsyncSession, ints: Integraciones) -> int:
    """Encola recordatorios vencidos para turnos reservados y futuros (E11, S16)."""
    momento = ahora()
    filas = await session.execute(
        select(Turno, Estudio, Paciente, CentroExtraccion)
        .join(Estudio, Estudio.id == Turno.estudio_id)
        .join(Paciente, Paciente.id == Estudio.paciente_id)
        .join(CentroExtraccion, CentroExtraccion.id == Turno.centro_id)
        .where(
            Turno.estado == EstadoTurno.RESERVADO,
            Turno.recordatorio_at.is_not(None),
            Turno.recordatorio_at <= momento,
            Turno.inicio > momento,
        )
        .with_for_update(of=Turno, skip_locked=True)
    )
    enviados = 0
    for turno, estudio, paciente, centro in filas:
        enviados += await turnos.encolar_recordatorio(session, turno, estudio, paciente, centro)
    return enviados


async def despachar_mails(session: AsyncSession, ints: Integraciones, limite: int = 50) -> int:
    """Envía los correos pendientes. Los rechazos definitivos salen de la cola de reintentos."""
    pendientes = await session.scalars(
        select(Notificacion)
        .where(Notificacion.mail_estado == EstadoMail.PENDIENTE)
        .order_by(Notificacion.id)
        .limit(limite)
        .with_for_update(of=Notificacion, skip_locked=True)
    )
    procesados = 0
    for notif in pendientes:
        assert notif.mail_destinatario is not None
        try:
            aviso_id = await ints.mail.enviar(
                destinatario=notif.mail_destinatario,
                asunto=notif.asunto,
                cuerpo=notif.cuerpo,
                clave=f"lisogen-notif-{notif.id}",  # estable: un reintento no duplica el aviso
            )
        except Exception as e:
            log.warning("No se pudo enviar la notificación %s: %s", notif.id, type(e).__name__)
            if not isinstance(e, ErrorMailApi) or not e.permanente:
                continue
            notif.mail_estado = EstadoMail.FALLIDO
        else:
            if aviso_id is None:
                notif.mail_estado = EstadoMail.ENVIADO
                notif.enviada_at = ahora()
            else:
                notif.mail_estado = EstadoMail.ENCOLADO
                notif.mail_aviso_id = aviso_id
                notif.mail_consultar_at = ahora() + INTERVALO_ESTADO_MAIL
        procesados += 1
    return procesados


async def consultar_estado_mails(session: AsyncSession, ints: Integraciones, limite: int = 50) -> int:
    """Consulta correos aceptados. Un fallo de consulta conserva el ID y permite volver a consultar."""
    api = ints.mail_api
    if api is None:
        return 0
    pendientes = await session.scalars(
        select(Notificacion)
        .where(Notificacion.mail_estado == EstadoMail.ENCOLADO, Notificacion.mail_consultar_at <= ahora())
        .order_by(Notificacion.mail_consultar_at, Notificacion.id)
        .limit(limite)
        .with_for_update(skip_locked=True)
    )
    completados = 0
    for notif in pendientes:
        assert notif.mail_aviso_id is not None and notif.mail_destinatario is not None
        # El cooldown también se aplica si el proveedor dejó de responder.
        notif.mail_consultar_at = ahora() + INTERVALO_ESTADO_MAIL
        try:
            respuesta = await api.estado(aviso_id=notif.mail_aviso_id)
        except (ErrorMailApi, ValueError) as e:
            log.warning(
                "No se pudo consultar el estado de la notificación %s: %s", notif.id, type(e).__name__
            )
            continue
        estado, enviada_at = interpretar_entrega(respuesta, notif.mail_destinatario)
        if estado == EstadoMail.ENCOLADO:
            continue
        notif.mail_estado = estado
        if estado == EstadoMail.ENVIADO:
            notif.enviada_at = enviada_at or ahora()
        notif.mail_consultar_at = None
        completados += 1
    return completados


async def simular_fedex(session: AsyncSession, ints: Integraciones) -> int:
    """Sólo en modo mock: FedEx "confirma" en la URL del Lote los retiros cuya hora ya pasó (E20 ep. 4)."""
    if get_settings().fedex_modo != "mock":
        return 0
    vencidos = list(
        await session.scalars(
            select(Lote.id).where(
                Lote.estado == EstadoLote.EN_ESPERA_RETIRO,
                Lote.retiro_programado_at.is_not(None),
                Lote.retiro_programado_at <= ahora(),
            )
        )
    )
    for lote_id in vencidos:
        await lotes.confirmar_retiro_fedex(session, lote_id, security.token_webhook("lote", lote_id))
    return len(vencidos)


async def consultar_retiros_fedex(session: AsyncSession, ints: Integraciones) -> int:
    """Modo real (E20 ep. 4): la API no tiene webhook, así que se consulta el estado de los retiros cuya
    hora ya pasó. Si falla la consulta de un Lote, se reintenta en la próxima corrida."""
    vencidos = await session.execute(
        select(Lote.id, Lote.fedex_retiro_id).where(
            Lote.estado == EstadoLote.EN_ESPERA_RETIRO,
            Lote.fedex_retiro_id.is_not(None),
            Lote.retiro_programado_at <= ahora(),
        )
    )
    retirados = 0
    for lote_id, retiro_id in vencidos.all():
        try:
            estado = await ints.fedex.consultar_retiro(retiro_id=retiro_id)
        except ErrorNegocio as e:
            log.warning("No se pudo consultar el retiro del Lote %s: %s", lote_id, e.code)
            continue
        if estado == "RETIRADO":
            await lotes.registrar_retiro(session, lote_id)
            retirados += 1
    return retirados


async def actualizar_retiros_fedex(session: AsyncSession, ints: Integraciones) -> int:
    if get_settings().fedex_modo == "api":
        return await consultar_retiros_fedex(session, ints)
    return await simular_fedex(session, ints)


async def procesar_reevaluaciones_vus(session: AsyncSession, ints: Integraciones) -> int:
    """Encola en Bioinformática las reevaluaciones anuales por VUS cuyo plazo venció (punto 11)."""
    return await reevaluaciones.procesar_vencidas(session)


TAREAS: dict[str, Tarea] = {
    "orden_del_dia": generar_ordenes_del_dia,
    "cierre_de_jornada": cierre_de_jornada,
    "recordatorios": enviar_recordatorios,
    "mails": despachar_mails,
    "estado_mails": consultar_estado_mails,
    "fedex": actualizar_retiros_fedex,
    "reevaluaciones_vus": procesar_reevaluaciones_vus,
}


async def ejecutar(nombre: str) -> int:
    """Corre una tarea en su propia transacción (scheduler y `python -m app.jobs <tarea>`)."""
    from app.db import get_sessionmaker

    async with get_sessionmaker()() as session:
        try:
            cantidad = await TAREAS[nombre](session, Integraciones(session, get_adaptadores()))
            await session.commit()
        except Exception:
            await session.rollback()
            log.exception("Falló la tarea %s", nombre)
            raise
    if cantidad:
        log.info("Tarea %s: %s procesados", nombre, cantidad)
    return cantidad
