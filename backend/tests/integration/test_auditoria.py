"""Auditoría (DECISIONES D5): historial de estados de Muestra y Lote, alta y edición del Paciente con el
valor anterior y el nuevo, y la vista `/auditoria` con lo que puede ver cada rol."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import security
from app.domain.enums import EstadoEstudio, EstadoLote, EstadoMuestra, EstadoTurno, RolUsuario
from app.integrations.registro import Adaptadores, Integraciones
from app.models import (
    AuditoriaAcceso,
    CentroExtraccion,
    Estudio,
    Lote,
    LoteEstadoHistorial,
    Muestra,
    MuestraEstadoHistorial,
    ObraSocial,
    Paciente,
    Transportista,
    Turno,
    Usuario,
)
from app.services import extracciones, logistica
from tests import factories, flujos
from tests.factories import headers
from tests.flujos import ok
from tests.integration.test_medico import _alta_paciente


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


async def _cuenta(session: AsyncSession, p: Paciente) -> Usuario:
    assert p.usuario_id is not None
    u = await session.get(Usuario, p.usuario_id)
    assert u is not None
    return u


async def _auditoria(cliente: httpx.AsyncClient, u: Usuario, **params: Any) -> list[dict[str, Any]]:
    return list(await ok(await cliente.get("/auditoria", params=params, headers=headers(u))))


# --- Historial de Muestra y Lote --------------------------------------------------------------


async def test_la_muestra_y_el_lote_registran_cada_cambio_con_quien_y_cuando(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
) -> None:
    transportista, admin = demo[RolUsuario.TRANSPORTISTA], demo[RolUsuario.ADMINISTRATIVO]
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    palermo = await session.scalar(
        select(CentroExtraccion.id).where(CentroExtraccion.nombre.contains("Palermo"))
    )
    p = await factories.paciente(session, medico)
    estudio = await factories.estudio_en(
        session, p, medico, EstadoEstudio.LISTO_PARA_RETIRAR, centro_id=palermo, urgente=True
    )
    t = await session.get(Transportista, transportista.id)
    assert t is not None
    await logistica.crear_orden(session, Integraciones(session, adaptadores), t, logistica.hoy())
    orden = await ok(await cliente.get("/transportista/orden-del-dia", headers=headers(transportista)))
    for parada in orden["paradas"]:
        await ok(
            await cliente.post(
                f"/transportista/paradas/{parada['id']}/recolectar", headers=headers(transportista)
            )
        )
    await ok(
        await cliente.post("/transportista/llegada", headers=headers(transportista))
    )  # urgente: se sella
    lote = await session.scalar(select(Lote).where(Lote.estado == EstadoLote.EN_ESPERA_RETIRO))
    assert lote is not None
    dia = await flujos.proximo_dia_habil(session)
    await ok(
        await cliente.post(
            f"/administrativo/lotes/{lote.id}/retiro",
            json={"fecha_hora": flujos.slot(dia, 11)},
            headers=headers(admin),
        )
    )
    await ok(
        await cliente.post(f"/integraciones/fedex/lotes/{lote.id}/{security.token_webhook('lote', lote.id)}")
    )
    await ok(
        await cliente.post(
            f"/administrativo/estudios/{estudio.id}/datos-crudos",
            files={"archivo": ("exoma.fastq.gz", b"@SEQ\nACGT\n", "application/gzip")},
            headers=headers(admin),
        )
    )

    muestra = await session.scalar(select(Muestra).where(Muestra.estudio_id == estudio.id))
    assert muestra is not None
    filas = list(
        await session.scalars(
            select(MuestraEstadoHistorial)
            .where(MuestraEstadoHistorial.muestra_id == muestra.id)
            .order_by(MuestraEstadoHistorial.id)
        )
    )
    assert [(f.estado_anterior, f.estado_nuevo, f.usuario_id) for f in filas] == [
        (EstadoMuestra.LISTO_PARA_RETIRAR, EstadoMuestra.EN_CAMINO_LAB_CENTRAL, transportista.id),
        (EstadoMuestra.EN_CAMINO_LAB_CENTRAL, EstadoMuestra.EN_LAB_CENTRAL, transportista.id),
        (EstadoMuestra.EN_LAB_CENTRAL, EstadoMuestra.EN_LOTE, transportista.id),
        (EstadoMuestra.EN_LOTE, EstadoMuestra.EN_VIAJE_COREA, None),  # FedEx: proceso automático
        (EstadoMuestra.EN_VIAJE_COREA, EstadoMuestra.PROCESADA, admin.id),
    ]
    assert all(f.created_at is not None for f in filas)
    assert lote.codigo in (filas[2].motivo or "")

    del_lote = list(
        await session.scalars(
            select(LoteEstadoHistorial)
            .where(LoteEstadoHistorial.lote_id == lote.id)
            .order_by(LoteEstadoHistorial.id)
        )
    )
    assert [(f.estado_anterior, f.estado_nuevo, f.usuario_id) for f in del_lote] == [
        (None, EstadoLote.EN_FORMACION, transportista.id),
        (EstadoLote.EN_FORMACION, EstadoLote.EN_ESPERA_RETIRO, None),
        (EstadoLote.EN_ESPERA_RETIRO, EstadoLote.EN_VIAJE_COREA, None),
        (EstadoLote.EN_VIAJE_COREA, EstadoLote.RECIBIDO, admin.id),
    ]

    # El detalle del Estudio muestra la Muestra con su historial (más reciente primero), también al Paciente
    detalle = await ok(
        await cliente.get(f"/paciente/estudios/{estudio.id}", headers=headers(await _cuenta(session, p)))
    )
    (m,) = detalle["muestras"]
    assert m["estado"] == "PROCESADA" and m["estado_etiqueta"] == "Procesada"
    assert [e["descripcion"] for e in m["historial"]][:2] == [
        "En viaje a Corea → Procesada",
        "En Lote → En viaje a Corea",
    ]
    assert m["historial"][0]["usuario"].endswith("(Administrativo)")
    assert m["historial"][1]["usuario"] == "Sistema"

    # El Transportista ve sólo lo que hizo él: recolectar, entregar, armar el Lote
    suyos = await _auditoria(cliente, transportista)
    assert suyos and {e["usuario_id"] for e in suyos} == {transportista.id}
    assert {e["entidad"] for e in suyos} == {"ESTUDIO", "MUESTRA", "LOTE"}
    assert [e["descripcion"] for e in await _auditoria(cliente, admin, entidad="LOTE")] == [
        "En viaje a Corea → Recibido en Corea",
        "En espera de retiro → En viaje a Corea",
        "En formación → En espera de retiro",
        "Inicio: En formación",
    ]


async def test_la_extraccion_abre_el_historial_de_la_muestra(
    session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    p = await factories.paciente(session, medico)
    estudio = await factories.estudio_en(session, p, medico, EstadoEstudio.TURNO_SACADO)
    centro = await session.scalar(select(CentroExtraccion.id).order_by(CentroExtraccion.id).limit(1))
    assert centro is not None
    turno = Turno(
        estudio_id=estudio.id,
        centro_id=centro,
        inicio=datetime(2026, 9, 2, 13, 0, tzinfo=UTC) + timedelta(minutes=15 * (estudio.id % 30)),
        estado=EstadoTurno.RESERVADO,
    )
    session.add(turno)
    await session.flush()
    muestra = await extracciones.registrar_extraccion(session, turno.id, Decimal("3.5"))
    await session.flush()
    fila = await session.scalar(
        select(MuestraEstadoHistorial).where(MuestraEstadoHistorial.muestra_id == muestra.id)
    )
    assert fila is not None
    assert (fila.estado_anterior, fila.estado_nuevo, fila.usuario_id) == (
        None,
        EstadoMuestra.LISTO_PARA_RETIRAR,
        None,
    )
    assert fila.motivo == "Muestra tomada (extracción 1, 3.5 ml)"


# --- Alta y edición del Paciente --------------------------------------------------------------


async def test_el_alta_queda_en_la_ficha_con_fecha_y_medico(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    r = await cliente.post("/medico/pacientes", json=await _alta_paciente(session), headers=headers(medico))
    assert r.status_code == 201, r.text
    ficha = await ok(await cliente.get(f"/medico/pacientes/{r.json()['id']}", headers=headers(medico)))
    assert ficha["alta_at"] is not None
    assert ficha["alta_por"] == f"{medico.nombre_completo} (Médico Tratante)"
    acciones = [c["accion"] for c in ficha["cambios"]]
    assert "ALTA_PACIENTE" in acciones and "VER_FICHA" not in acciones  # las consultas no son cambios


async def test_editar_paciente_registra_valor_anterior_y_nuevo(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    os_id = await session.scalar(select(ObraSocial.id).order_by(ObraSocial.id).limit(1))
    os_nombre = await session.scalar(select(ObraSocial.nombre).where(ObraSocial.id == os_id))
    p = await factories.paciente(session, medico)
    url = f"/medico/pacientes/{p.id}"

    ficha = await ok(
        await cliente.patch(
            url,
            json={"telefono": "1166667777", "obra_social_id": os_id, "nro_afiliado": "A-123"},
            headers=headers(medico),
        )
    )
    assert ficha["telefono"] == "1166667777" and ficha["obra_social"] == os_nombre
    (edicion,) = [c for c in ficha["cambios"] if c["accion"] == "EDITAR_PACIENTE"]
    assert [(c["campo"], c["antes"], c["despues"]) for c in edicion["cambios"]] == [
        ("telefono", "1145550001", "1166667777"),
        ("obra_social", None, os_nombre),
        ("nro_afiliado", None, "A-123"),
    ]
    assert edicion["usuario"].endswith("(Médico Tratante)")
    assert edicion["descripcion"] == "Modificó datos del Paciente: teléfono, obra social, n.º de afiliado"
    cuenta = await _cuenta(session, p)
    await session.refresh(cuenta)
    assert cuenta.telefono == "1166667777"  # la cuenta del Paciente queda igual que su ficha

    # Sin Obra Social el número de afiliado se borra; lo mismo que ya tiene no genera un registro nuevo
    ficha = await ok(await cliente.patch(url, json={"obra_social_id": None}, headers=headers(medico)))
    assert ficha["obra_social"] is None and ficha["nro_afiliado"] is None
    await ok(await cliente.patch(url, json={"telefono": "1166667777"}, headers=headers(medico)))
    ediciones = await session.scalars(
        select(AuditoriaAcceso).where(
            AuditoriaAcceso.entidad_id == p.id, AuditoriaAcceso.accion == "EDITAR_PACIENTE"
        )
    )
    assert len(list(ediciones)) == 2
    consultas = await session.scalars(
        select(AuditoriaAcceso).where(
            AuditoriaAcceso.entidad_id == p.id, AuditoriaAcceso.accion == "VER_FICHA"
        )
    )
    assert list(consultas) == []  # editar no cuenta como consultar la ficha


@pytest.mark.parametrize(
    ("datos", "codigo"),
    [
        ({"nombre": None}, "DATO_OBLIGATORIO"),
        ({"obra_social_id": 99999}, "OBRA_SOCIAL_INVALIDA"),
        ({"telefono": "abc"}, "DATOS_INVALIDOS"),
        ({"email_contacto": "no-es-mail"}, "DATOS_INVALIDOS"),
    ],
)
async def test_editar_paciente_valida(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    demo: dict[RolUsuario, Usuario],
    datos: dict[str, Any],
    codigo: str,
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    p = await factories.paciente(session, medico)
    r = await cliente.patch(f"/medico/pacientes/{p.id}", json=datos, headers=headers(medico))
    assert r.status_code == 422 and r.json()["code"] == codigo


async def test_solo_el_medico_a_cargo_edita(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    p = await factories.paciente(session, demo[RolUsuario.MEDICO_TRATANTE])
    otro = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    r = await cliente.patch(
        f"/medico/pacientes/{p.id}", json={"telefono": "1100000000"}, headers=headers(otro)
    )
    assert r.status_code == 403
    r = await cliente.patch(
        f"/medico/pacientes/{p.id}",
        json={"telefono": "1100000000"},
        headers=headers(demo[RolUsuario.ADMINISTRATIVO]),
    )
    assert r.status_code == 403


async def test_vincular_familia_guarda_el_numero_anterior(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    p, otro = await factories.paciente(session, medico), await factories.paciente(session, medico)
    anterior, destino = p.familia_codigo, otro.familia_codigo
    await ok(
        await cliente.put(
            f"/medico/pacientes/{p.id}/familia", json={"familia_codigo": destino}, headers=headers(medico)
        )
    )
    ficha = await ok(await cliente.get(f"/medico/pacientes/{p.id}", headers=headers(medico)))
    (vinculo,) = [c for c in ficha["cambios"] if c["accion"] == "VINCULAR_FAMILIA"]
    assert vinculo["cambios"] == [
        {"campo": "familia_codigo", "etiqueta": "Número de familia", "antes": anterior, "despues": destino}
    ]


# --- Vista Auditoría: lo que ve cada rol ------------------------------------------------------


async def _dos_estudios(
    session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> tuple[Estudio, Paciente, Estudio, Paciente, Usuario]:
    """Un Estudio del Médico demo y otro de un segundo Médico, cada uno con su Paciente."""
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    otro_medico = await factories.usuario(session, RolUsuario.MEDICO_TRATANTE)
    p1, p2 = await factories.paciente(session, medico), await factories.paciente(session, otro_medico)
    e1 = await factories.estudio_en(session, p1, medico, EstadoEstudio.PAGADO)
    e2 = await factories.estudio_en(session, p2, otro_medico, EstadoEstudio.PAGADO)
    return e1, p1, e2, p2, otro_medico


async def test_gerente_y_administrativo_ven_todo_y_las_consultas(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    e1, p1, e2, _, _ = await _dos_estudios(session, demo)
    await ok(
        await cliente.get(f"/medico/pacientes/{p1.id}", headers=headers(demo[RolUsuario.MEDICO_TRATANTE]))
    )
    for rol in (RolUsuario.GERENTE_MEDICO, RolUsuario.ADMINISTRATIVO):
        eventos = await _auditoria(cliente, demo[rol])
        referencias = {e["referencia"] for e in eventos}
        assert {e1.codigo, e2.codigo} <= referencias
        assert not any(e["es_consulta"] for e in eventos)
        con_consultas = await _auditoria(cliente, demo[rol], incluir_consultas=True)
        assert any(e["accion"] == "VER_FICHA" and e["paciente_id"] == p1.id for e in con_consultas)
    fechas = [e["fecha"] for e in await _auditoria(cliente, demo[RolUsuario.GERENTE_MEDICO])]
    assert fechas == sorted(fechas, reverse=True)


async def test_medico_ve_solo_sus_estudios_y_pacientes(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    e1, p1, e2, p2, _ = await _dos_estudios(session, demo)
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    await ok(
        await cliente.patch(
            f"/medico/pacientes/{p1.id}", json={"telefono": "1177778888"}, headers=headers(medico)
        )
    )
    eventos = await _auditoria(cliente, medico, incluir_consultas=True)
    estudios = {e["estudio_id"] for e in eventos if e["entidad"] == "ESTUDIO"}
    assert e1.id in estudios and e2.id not in estudios
    pacientes = {e["paciente_id"] for e in eventos if e["entidad"] == "PACIENTE"}
    assert p1.id in pacientes and p2.id not in pacientes
    assert not any(e["entidad"] == "LOTE" or e["es_consulta"] for e in eventos)


async def test_paciente_ve_solo_lo_suyo(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    e1, p1, e2, _, _ = await _dos_estudios(session, demo)
    medico = demo[RolUsuario.MEDICO_TRATANTE]
    await ok(
        await cliente.patch(
            f"/medico/pacientes/{p1.id}", json={"telefono": "1177778888"}, headers=headers(medico)
        )
    )
    eventos = await _auditoria(cliente, await _cuenta(session, p1), incluir_consultas=True)
    assert {e["estudio_id"] for e in eventos if e["entidad"] == "ESTUDIO"} == {e1.id}
    assert {e["paciente_id"] for e in eventos} == {p1.id}
    assert any(e["accion"] == "EDITAR_PACIENTE" for e in eventos)
    assert not any(e["es_consulta"] for e in eventos)
    assert e2.codigo not in {e["referencia"] for e in eventos}


async def test_transportista_y_bioinformatico_ven_lo_que_hicieron(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    await _dos_estudios(session, demo)
    assert await _auditoria(cliente, demo[RolUsuario.TRANSPORTISTA]) == []
    assert await _auditoria(cliente, demo[RolUsuario.BIOINFORMATICO]) == []


async def test_filtros_por_entidad_estudio_y_fecha(
    cliente: httpx.AsyncClient, session: AsyncSession, demo: dict[RolUsuario, Usuario]
) -> None:
    e1, *_ = await _dos_estudios(session, demo)
    gerente = demo[RolUsuario.GERENTE_MEDICO]
    del_estudio = await _auditoria(cliente, gerente, estudio_id=e1.id)
    assert del_estudio and {e["estudio_id"] for e in del_estudio} == {e1.id}
    assert [e["descripcion"] for e in reversed(del_estudio)] == [
        "Inicio: Creado",
        "Creado → Por Pagar",
        "Por Pagar → Pagado",
    ]
    assert {e["entidad"] for e in await _auditoria(cliente, gerente, entidad="PACIENTE")} <= {"PACIENTE"}
    assert await _auditoria(cliente, gerente, desde="2020-01-01", hasta="2020-01-31") == []
    assert len(await _auditoria(cliente, gerente, limite=2)) == 2
    r = await cliente.get("/auditoria", params={"entidad": "OTRA"}, headers=headers(gerente))
    assert r.status_code == 422
    assert (await cliente.get("/auditoria")).status_code == 401


async def test_el_seed_deja_historial_completo(session: AsyncSession, adaptadores: Adaptadores) -> None:
    """Como el seed usa los servicios reales, cada Muestra, Lote y Paciente tiene su historial."""
    from app.seed.cargar import cargar
    from app.seed.estudios import cargar_estudios

    await cargar(session)
    await cargar_estudios(session, Integraciones(session, adaptadores))
    for m in await session.scalars(select(Muestra)):
        estados = list(
            await session.scalars(
                select(MuestraEstadoHistorial.estado_nuevo)
                .where(MuestraEstadoHistorial.muestra_id == m.id)
                .order_by(MuestraEstadoHistorial.id)
            )
        )
        assert estados[0] == EstadoMuestra.LISTO_PARA_RETIRAR and estados[-1] == m.estado
    for lote in await session.scalars(select(Lote)):
        ultimo = await session.scalar(
            select(LoteEstadoHistorial.estado_nuevo)
            .where(LoteEstadoHistorial.lote_id == lote.id)
            .order_by(LoteEstadoHistorial.id.desc())
            .limit(1)
        )
        assert ultimo == lote.estado
