"""`/auditoria`: cambios de estado de Estudios, Muestras y Lotes y cambios del Paciente, con quién y cuándo
(DECISIONES D5). Todos los roles la usan; cada uno ve sólo lo que ya puede ver (ver services/auditoria)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Sesion, UsuarioActual
from app.schemas.comun import EntidadAuditada, Error, EventoAuditoria
from app.services import auditoria

router = APIRouter(prefix="/auditoria", tags=["auditoria"], responses={401: {"model": Error}})


@router.get("", response_model=list[EventoAuditoria], summary="Auditoría de cambios")
async def listar(
    usuario: UsuarioActual,
    session: Sesion,
    entidad: Annotated[list[EntidadAuditada] | None, Query(description="Vacío: todas")] = None,
    desde: Annotated[date | None, Query(description="Día inicial (hora de Argentina)")] = None,
    hasta: Annotated[date | None, Query(description="Día final, incluido")] = None,
    estudio_id: int | None = None,
    paciente_id: int | None = None,
    incluir_consultas: Annotated[
        bool, Query(description="Suma las consultas (VER_*). Sólo Gerente Médico y Administrativo")
    ] = False,
    limite: Annotated[int, Query(ge=1, le=auditoria.LIMITE_MAXIMO)] = 200,
) -> list[EventoAuditoria]:
    """Más reciente primero."""
    filtros = auditoria.Filtros(
        entidades=frozenset(entidad) if entidad else auditoria.Filtros().entidades,
        desde=desde,
        hasta=hasta,
        incluir_consultas=incluir_consultas,
        estudio_id=estudio_id,
        paciente_id=paciente_id,
        limite=limite,
    )
    return await auditoria.eventos(session, usuario, filtros)
