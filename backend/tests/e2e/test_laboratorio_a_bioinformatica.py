"""Punto 9 del plan de arreglos: Laboratorio Central, Lote, FedEx y regreso de datos de Corea.

Recorre por la API, con el rol de cada actor, el circuito desde que el Transportista entrega las Muestras
hasta que el Estudio queda en la bandeja de Bioinformática, incluida la vuelta completa cuando Corea
informa mala calidad: nueva extracción sin costo, otro Lote, otro retiro y recién ahí los datos crudos.
Como en test_punta_a_punta, Tomar Muestra y la Orden del Día (job de las 06:00) llaman al servicio."""

from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import security
from app.domain.enums import EstadoEstudio, EstadoLote, EstadoMuestra, RolUsuario
from app.integrations.registro import Adaptadores
from app.models import (
    CentroExtraccion,
    DatosCrudos,
    Lote,
    MovimientoFinanciero,
    Muestra,
    Notificacion,
    Transportista,
    Usuario,
)
from app.models.logistica import MuestraEstadoHistorial
from app.services.extracciones import registrar_extraccion
from tests import factories, flujos
from tests.e2e.test_punta_a_punta import _alta_paciente, _orden_de_hoy, _palermo, _recolectar_y_entregar
from tests.factories import headers
from tests.flujos import ok

E = EstadoEstudio
M = EstadoMuestra


@pytest.fixture
async def demo(session: AsyncSession) -> dict[RolUsuario, Usuario]:
    return await factories.seed(session)


async def _lote(cliente: httpx.AsyncClient, admin: Usuario, codigo: str) -> dict[str, Any]:
    lotes = await ok(await cliente.get("/administrativo/lotes", headers=headers(admin)))
    return next(lote for lote in lotes if lote["codigo"] == codigo)


async def _retiro_fedex(
    cliente: httpx.AsyncClient, session: AsyncSession, admin: Usuario, codigo: str
) -> Lote:
    """E20: el Administrativo programa el retiro y FedEx confirma que lo retiró (webhook)."""
    lote = await session.scalar(select(Lote).where(Lote.codigo == codigo))
    assert lote is not None
    dia = await flujos.proximo_dia_habil(session)
    await ok(
        await cliente.post(
            f"/administrativo/lotes/{lote.id}/retiro",
            json={"fecha_hora": flujos.slot(dia, 11)},
            headers=headers(admin),
        )
    )
    programado = await _lote(cliente, admin, codigo)
    assert programado["estado"] == "EN_ESPERA_RETIRO" and programado["retiro_programado_at"] is not None
    url = f"/integraciones/fedex/lotes/{lote.id}/{security.token_webhook('lote', lote.id)}"
    await ok(await cliente.post(url))
    await ok(await cliente.post(url))  # FedEx puede avisar dos veces: no cambia nada
    await session.refresh(lote)
    assert lote.estado == EstadoLote.EN_VIAJE_COREA and lote.fedex_confirmado_at is not None
    return lote


async def _historial(session: AsyncSession, muestra_id: int) -> list[tuple[M | None, M, int | None]]:
    filas = await session.scalars(
        select(MuestraEstadoHistorial)
        .where(MuestraEstadoHistorial.muestra_id == muestra_id)
        .order_by(MuestraEstadoHistorial.created_at, MuestraEstadoHistorial.id)
    )
    return [(f.estado_anterior, f.estado_nuevo, f.usuario_id) for f in filas]


async def _pendientes_bio(cliente: httpx.AsyncClient, bio: Usuario) -> set[int]:
    return {e["id"] for e in await ok(await cliente.get("/bioinformatico/pendientes", headers=headers(bio)))}


async def test_mala_calidad_en_corea_y_vuelta_completa_hasta_bioinformatica(
    cliente: httpx.AsyncClient,
    session: AsyncSession,
    adaptadores: Adaptadores,
    demo: dict[RolUsuario, Usuario],
) -> None:
    medico, admin = demo[RolUsuario.MEDICO_TRATANTE], demo[RolUsuario.ADMINISTRATIVO]
    transportista, bio = demo[RolUsuario.TRANSPORTISTA], demo[RolUsuario.BIOINFORMATICO]
    palermo = await _palermo(session)

    pid, paciente = await _alta_paciente(cliente, session, medico)
    eid = (await flujos.alta_estudio(cliente, session, medico, pid))["id"]
    await flujos.emitir_presupuesto(cliente, admin, eid)
    await flujos.pagar(cliente, paciente, eid)
    dia = await flujos.proximo_dia_habil(session)
    turno = await flujos.sacar_turno(cliente, paciente, eid, palermo, flujos.slot(dia, 9, 30))
    muestra1 = await registrar_extraccion(session, turno["id"], Decimal("3"))
    otros = []
    for _ in range(9):  # el Lote se completa con 10 Muestras
        otro = await factories.paciente(session, medico)
        otros.append(
            (await factories.estudio_en(session, otro, medico, E.LISTO_PARA_RETIRAR, centro_id=palermo)).id
        )

    # Laboratorio Central: entrega del Transportista, se arma y se sella el Lote (E25)
    await _orden_de_hoy(session, adaptadores, transportista)
    llegada = await _recolectar_y_entregar(cliente, transportista)
    assert llegada["recibidas"] == 10 and len(llegada["lotes_sellados"]) == 1
    codigo1 = llegada["lotes_sellados"][0]
    sellado = await _lote(cliente, admin, codigo1)
    assert sellado["estado"] == "EN_ESPERA_RETIRO" and sellado["autorizacion_url"] is not None
    assert await flujos.estado(cliente, admin, eid) == "EN_ESPERA_RETIRO"

    # FedEx (E20)
    lote1 = await _retiro_fedex(cliente, session, admin, codigo1)
    for estudio_id in (eid, *otros):
        assert await flujos.estado(cliente, admin, estudio_id) == "EN_VIAJE_COREA"

    # Corea informa mala calidad (E22): mismo Estudio, sin costo, vuelve a Pagado y se avisa
    await ok(
        await cliente.post(
            f"/administrativo/estudios/{eid}/reextraccion",
            json={"motivo": "MALA_CALIDAD", "detalle": "Hemólisis"},
            headers=headers(admin),
        )
    )
    assert await flujos.estado(cliente, admin, eid) == "PAGADO"
    await session.refresh(lote1)
    assert lote1.estado == EstadoLote.RECIBIDO  # Corea ya tiene el Lote (SUPUESTO S45)
    aviso = await session.scalar(
        select(Notificacion).where(
            Notificacion.usuario_id == paciente.id, Notificacion.cuerpo.contains("nuevo Turno")
        )
    )
    assert aviso is not None
    r = await cliente.post(
        f"/administrativo/estudios/{eid}/datos-crudos",
        files={"archivo": ("x.fastq.gz", b"@SEQ\nACGT\n", "application/gzip")},
        headers=headers(admin),
    )
    assert r.status_code == 409  # ya no tiene una Muestra en Corea

    # Los demás del Lote siguen: datos crudos (E21) y quedan en la bandeja de Bioinformática
    await ok(
        await cliente.post(
            f"/administrativo/estudios/{otros[0]}/datos-crudos",
            files={"archivo": ("otro.fastq.gz", b"@SEQ\nACGT\n", "application/gzip")},
            headers=headers(admin),
        )
    )
    assert await flujos.estado(cliente, admin, otros[0]) == "EN_ANALISIS_BIOINFORMATICA"
    bandeja = await _pendientes_bio(cliente, bio)
    assert otros[0] in bandeja and eid not in bandeja

    # Segunda extracción en un Centro de otra provincia, con su Transportista
    provincia_palermo = await session.scalar(
        select(CentroExtraccion.provincia_id).where(CentroExtraccion.id == palermo)
    )
    centro2 = await session.scalar(
        select(CentroExtraccion)
        .where(CentroExtraccion.activo.is_(True), CentroExtraccion.provincia_id != provincia_palermo)
        .order_by(CentroExtraccion.id)
        .limit(1)
    )
    assert centro2 is not None
    transportista2 = await factories.usuario(session, RolUsuario.TRANSPORTISTA)
    session.add(Transportista(usuario_id=transportista2.id, provincia_id=centro2.provincia_id))
    await session.flush()
    turno2 = await flujos.sacar_turno(cliente, paciente, eid, centro2.id, flujos.slot(dia, 10))
    muestra2 = await registrar_extraccion(session, turno2["id"], Decimal("4"))
    assert muestra2.nro_extraccion == 2
    for _ in range(9):
        otro = await factories.paciente(session, medico)
        await factories.estudio_en(session, otro, medico, E.LISTO_PARA_RETIRAR, centro_id=centro2.id)
    await _orden_de_hoy(session, adaptadores, transportista2)
    llegada2 = await _recolectar_y_entregar(cliente, transportista2)
    assert llegada2["recibidas"] == 10 and len(llegada2["lotes_sellados"]) == 1
    codigo2 = llegada2["lotes_sellados"][0]
    assert codigo2 != codigo1
    await _retiro_fedex(cliente, session, admin, codigo2)
    assert await flujos.estado(cliente, admin, eid) == "EN_VIAJE_COREA"

    # Ahora sí: datos crudos de la segunda Muestra y el Estudio entra a la bandeja de Bioinformática
    await ok(
        await cliente.post(
            f"/administrativo/estudios/{eid}/datos-crudos",
            files={"archivo": ("exoma.fastq.gz", b"@SEQ\nACGT\n", "application/gzip")},
            headers=headers(admin),
        )
    )
    assert await flujos.estado(cliente, admin, eid) == "EN_ANALISIS_BIOINFORMATICA"
    assert eid in await _pendientes_bio(cliente, bio)
    datos = await session.scalar(select(DatosCrudos).where(DatosCrudos.estudio_id == eid))
    assert datos is not None and datos.muestra_id == muestra2.id
    pagos = await session.scalar(
        select(func.count()).select_from(MovimientoFinanciero).where(MovimientoFinanciero.estudio_id == eid)
    )
    assert pagos == 1  # la nueva extracción no se cobra

    # Cada cambio de estado de las dos Muestras quedó registrado, con quién lo hizo (None = sistema)
    assert await _historial(session, muestra1.id) == [
        (None, M.LISTO_PARA_RETIRAR, None),
        (M.LISTO_PARA_RETIRAR, M.EN_CAMINO_LAB_CENTRAL, transportista.id),
        (M.EN_CAMINO_LAB_CENTRAL, M.EN_LAB_CENTRAL, transportista.id),
        (M.EN_LAB_CENTRAL, M.EN_LOTE, transportista.id),
        (M.EN_LOTE, M.EN_VIAJE_COREA, None),
        (M.EN_VIAJE_COREA, M.MALA_CALIDAD, admin.id),
    ]
    assert await _historial(session, muestra2.id) == [
        (None, M.LISTO_PARA_RETIRAR, None),
        (M.LISTO_PARA_RETIRAR, M.EN_CAMINO_LAB_CENTRAL, transportista2.id),
        (M.EN_CAMINO_LAB_CENTRAL, M.EN_LAB_CENTRAL, transportista2.id),
        (M.EN_LAB_CENTRAL, M.EN_LOTE, transportista2.id),
        (M.EN_LOTE, M.EN_VIAJE_COREA, None),
        (M.EN_VIAJE_COREA, M.PROCESADA, admin.id),
    ]
    muestras = list(await session.scalars(select(Muestra.estado).where(Muestra.estudio_id == eid)))
    assert sorted(muestras) == sorted([M.MALA_CALIDAD, M.PROCESADA])
