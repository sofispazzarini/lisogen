"""Historial de cambios de estado de una muestra."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import EstadoMuestra
from app.models.logistica import MuestraEstadoHistorial


def registrar_cambio_estado(
    session: AsyncSession,
    muestra_id: int,
    anterior: EstadoMuestra | None,
    nuevo: EstadoMuestra,
    *,
    usuario_id: int | None,
    momento: datetime,
) -> None:
    """Registra el cambio en la transacción del evento que lo produce.

    El flujo llamador protege la transición concurrente. Anterior nulo identifica
    el alta y usuario nulo, una transición automática.
    """
    if anterior != nuevo:
        session.add(MuestraEstadoHistorial(
            muestra_id=muestra_id,
            estado_anterior=anterior,
            estado_nuevo=nuevo,
            usuario_id=usuario_id,
            created_at=momento,
        ))
