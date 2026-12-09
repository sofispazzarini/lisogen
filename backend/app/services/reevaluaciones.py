"""Reevaluación anual por VUS (punto 11): programación al confirmar resultado y activación al vencer."""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import EstadoReevaluacionVus
from app.domain.reglas import fecha_reevaluacion_vus
from app.models import DatosCrudos, Estudio, ReevaluacionVus
from app.schemas.comun import ResultadoDetallado
from app.services import estudios
from app.services.comun import ahora


async def programar_si_corresponde(
    session: AsyncSession,
    estudio: Estudio,
    detalle: ResultadoDetallado,
    confirmado_at: datetime,
) -> list[ReevaluacionVus]:
    """Programa un ciclo anual por cada patología marcada explícitamente como sin resolver por VUS.

    - Aplica sólo a resultados nuevos con evaluación por patología (`POR_PATOLOGIA`).
    - No reprograma automáticamente una reevaluación VUS (1 ciclo anual; repetición pendiente de definición).
    - Conserva la selección histórica de `genes_evaluados` de cada patología.
    """
    if detalle.formato != "POR_PATOLOGIA":
        return []
    es_reevaluacion_vus = await session.scalar(
        select(ReevaluacionVus.id)
        .where(ReevaluacionVus.estudio_reevaluacion_id == estudio.id)
        .limit(1)
    )
    if es_reevaluacion_vus is not None:
        return []

    elegibles = [
        p
        for p in detalle.patologias
        if p.sin_resolver_por_vus and p.patologia_id is not None and p.genes_evaluados
    ]
    if not elegibles:
        return []

    exoma_id = estudio.estudio_origen_id or estudio.id
    if await session.scalar(select(DatosCrudos.id).where(DatosCrudos.estudio_id == exoma_id)) is None:
        return []

    programada_para = fecha_reevaluacion_vus(confirmado_at)
    valores = [
        {
            "estudio_origen_id": estudio.id,
            "exoma_id": exoma_id,
            "patologia_id": p.patologia_id,
            "genes_evaluados": list(p.genes_evaluados),
            "programada_para": programada_para,
            "estado": EstadoReevaluacionVus.PENDIENTE,
        }
        for p in elegibles
    ]
    await session.execute(
        insert(ReevaluacionVus)
        .values(valores)
        .on_conflict_do_nothing(
            index_elements=[ReevaluacionVus.estudio_origen_id, ReevaluacionVus.patologia_id]
        )
    )
    return list(
        await session.scalars(
            select(ReevaluacionVus)
            .where(ReevaluacionVus.estudio_origen_id == estudio.id)
            .order_by(ReevaluacionVus.patologia_id)
        )
    )


async def procesar_vencidas(session: AsyncSession) -> int:
    """Encola en Bioinformática las reevaluaciones VUS vencidas.

    Agrupa por `estudio_origen_id` sólo las patologías ya vencidas en esta corrida: si otra patología del
    mismo estudio vence más adelante, permanece `PENDIENTE` y entrará en una reevaluación posterior.
    """
    momento = ahora()
    vencidas = list(
        await session.scalars(
            select(ReevaluacionVus)
            .where(
                ReevaluacionVus.estado == EstadoReevaluacionVus.PENDIENTE,
                ReevaluacionVus.programada_para <= momento,
            )
            .order_by(ReevaluacionVus.estudio_origen_id, ReevaluacionVus.patologia_id)
            .with_for_update(skip_locked=True)
        )
    )
    if not vencidas:
        return 0

    por_origen: dict[int, list[ReevaluacionVus]] = defaultdict(list)
    for fila in vencidas:
        por_origen[fila.estudio_origen_id].append(fila)

    procesados = 0
    for estudio_origen_id, filas in por_origen.items():
        async with session.begin_nested():
            estudio_origen = await session.get(Estudio, estudio_origen_id)
            exoma = await session.get(Estudio, filas[0].exoma_id)
            if estudio_origen is None or exoma is None:
                continue
            nuevo = await estudios.crear_reevaluacion_vus(
                session,
                estudio_origen=estudio_origen,
                exoma=exoma,
                patologias_y_genes=[(f.patologia_id, list(f.genes_evaluados)) for f in filas],
            )
            for fila in filas:
                fila.estado = EstadoReevaluacionVus.ENCOLADA
                fila.estudio_reevaluacion_id = nuevo.id
                fila.procesada_at = momento
        procesados += 1
    return procesados
