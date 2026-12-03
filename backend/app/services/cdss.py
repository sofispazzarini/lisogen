"""Módulo 4 (CDSS · genExoma): sugerencias diagnósticas por síntomas SNOMED y configuración de estrategia.

Es un soporte a la decisión clínica (no reemplaza la validación local de LisoGen ni confirma diagnóstico).
Toda llamada pasa por `Integraciones.cdss`, por lo que queda registrada en `integracion_log` sin PII."""

import logging
import unicodedata
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errores import ErrorNegocio
from app.integrations.ports import ErrorCdss, EstrategiaCdss
from app.integrations.registro import Integraciones
from app.models import PacienteSintoma, Patologia, Usuario
from app.schemas.roles import (
    CdssConfiguracionCompletaSalida,
    CdssConfiguracionSalida,
    CdssDiagnosticoSalida,
    CdssEstrategiaInfoSalida,
    CdssPatologiaSalida,
    CdssPatologiaSugeridaSalida,
    CdssPuestoRankingSalida,
    CdssSaludSalida,
    CdssSintomaSalida,
)
from app.services import pacientes

logger = logging.getLogger(__name__)

_NOMBRES_LOCALES: Final[dict[str, tuple[str, ...]]] = {
    "FABRY": ("fabry",),
    "POMPE": ("pompe",),
    "GAUCHER": ("gaucher",),
    "ASMD": ("asmd",),
    "MPS1": ("mps 1", "mps1", "mps i"),
}


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.lower().split())


def _rechazo(e: ErrorCdss) -> ErrorNegocio:
    if e.status == 401:
        logger.error("API de CDSS: HTTP 401, revisar CDSS_API_KEY")
        return ErrorNegocio(
            "CDSS_NO_DISPONIBLE",
            "El servicio CDSS no está disponible por ahora. Avisá a soporte.",
            status=502,
        )
    if e.status == 422:
        campos = [d.ruta for d in e.detalles if d.ruta]
        return ErrorNegocio(
            "CDSS_DATOS_INVALIDOS",
            e.detalle or "Los datos enviados al CDSS no son válidos.",
            status=422,
            campos=campos,
        )
    if e.status == 503:
        return ErrorNegocio(
            "CDSS_NO_DISPONIBLE",
            e.detalle or "El servicio CDSS no está disponible en este momento.",
            status=502,
        )
    logger.warning("API de CDSS sin respuesta válida: HTTP %s (%s)", e.status, e.codigo)
    return ErrorNegocio(
        "CDSS_SIN_RESPUESTA",
        "El servicio CDSS no respondió a tiempo. Si estaba en reposo puede demorar unos segundos: "
        "probá de nuevo.",
        status=502,
    )


async def _mapa_patologias_locales(session: AsyncSession) -> dict[str, int]:
    """Mapea códigos del CDSS (`FABRY`, `MPS1`, …) al `id` de la Patología local, si existe."""
    por_nombre: dict[str, int] = {}
    for pid, nombre in await session.execute(select(Patologia.id, Patologia.nombre)):
        por_nombre[_normalizar(nombre)] = pid
    mapa: dict[str, int] = {}
    for codigo, variantes in _NOMBRES_LOCALES.items():
        for variante in variantes:
            if variante in por_nombre:
                mapa[codigo] = por_nombre[variante]
                break
    return mapa


async def sugerir_por_sintomas(
    session: AsyncSession, ints: Integraciones, sintomas: list[int]
) -> CdssDiagnosticoSalida:
    codigos = list(dict.fromkeys(str(s) for s in sintomas))
    try:
        resultado = await ints.cdss.diagnosticar(sintomas=codigos)
    except ErrorCdss as e:
        raise _rechazo(e) from e
    locales = await _mapa_patologias_locales(session)
    return CdssDiagnosticoSalida(
        compatible=resultado.compatible,
        estrategia=resultado.estrategia,
        patologias=[
            CdssPatologiaSugeridaSalida(
                codigo=p.codigo,
                nombre=p.nombre,
                patologia_id=locales.get(p.codigo.upper()),
            )
            for p in resultado.patologias
        ],
        ranking=[
            CdssPuestoRankingSalida(
                codigo=r.codigo,
                puntaje=r.puntaje,
                cardinales_coincidentes=r.cardinales_coincidentes,
                sintomas_coincidentes=r.sintomas_coincidentes,
            )
            for r in resultado.ranking
        ],
        mensaje=resultado.mensaje,
    )


async def sugerir_para_paciente(
    session: AsyncSession, ints: Integraciones, medico: Usuario, paciente_id: int
) -> CdssDiagnosticoSalida:
    paciente = await pacientes.paciente_del_medico(session, medico, paciente_id)
    sintomas = list(
        await session.scalars(
            select(PacienteSintoma.concept_id)
            .where(PacienteSintoma.paciente_id == paciente.id)
            .order_by(PacienteSintoma.concept_id)
        )
    )
    if not sintomas:
        raise ErrorNegocio(
            "PACIENTE_SIN_SINTOMAS", "El Paciente no tiene síntomas cargados para consultar al CDSS."
        )
    return await sugerir_por_sintomas(session, ints, sintomas)


async def catalogo(ints: Integraciones) -> list[CdssPatologiaSalida]:
    try:
        items = await ints.cdss.patologias()
    except ErrorCdss as e:
        raise _rechazo(e) from e
    return [
        CdssPatologiaSalida(
            codigo=p.codigo,
            nombre=p.nombre,
            sintomas=[
                CdssSintomaSalida(
                    snomed_codigo=s.snomed_codigo,
                    termino=s.termino,
                    es_cardinal=s.es_cardinal,
                )
                for s in p.sintomas
            ],
        )
        for p in items
    ]


async def salud(ints: Integraciones) -> CdssSaludSalida:
    s = await ints.cdss.salud()
    return CdssSaludSalida(disponible=s.disponible, status=s.status, db=s.db, detalle=s.detalle)


async def configuracion_completa(
    ints: Integraciones, modo: Literal["mock", "api"]
) -> CdssConfiguracionCompletaSalida:
    try:
        estado = await salud(ints)
        cfg = await ints.cdss.configuracion()
        estrategias = await ints.cdss.estrategias()
    except ErrorCdss as e:
        raise _rechazo(e) from e
    return CdssConfiguracionCompletaSalida(
        modo=modo,
        cliente=cfg.cliente,
        estrategia=cfg.estrategia,
        estrategias=[
            CdssEstrategiaInfoSalida(codigo=item.codigo, descripcion=item.descripcion) for item in estrategias
        ],
        salud=estado,
    )


async def cambiar_estrategia(
    ints: Integraciones, estrategia: EstrategiaCdss
) -> CdssConfiguracionSalida:
    try:
        cfg = await ints.cdss.cambiar_estrategia(estrategia=estrategia)
    except ErrorCdss as e:
        raise _rechazo(e) from e
    return CdssConfiguracionSalida(cliente=cfg.cliente, estrategia=cfg.estrategia)
