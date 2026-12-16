"""`/api/bi`: tablero de BI del Gerente Médico. Lee el DW (`lisogen_dw`) con el rol bi_reader y sólo agrega.

Los niveles son Literal (FastAPI responde 422 a cualquier otro valor) y eligen columnas fijas en
app/bi/consultas.py; los filtros van como parámetros enlazados."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from app.api.deps import requiere_rol
from app.bi import consultas
from app.bi.consultas import (
    Filtros,
    NivelCuellos,
    NivelLogistica,
    NivelMedico,
    NivelPatologia,
    NivelPlata,
)
from app.bi.db import ConexionDW
from app.bi.schemas import (
    RespuestaCuellos,
    RespuestaDiagnostico,
    RespuestaEstudiosPositividad,
    RespuestaFiltros,
    RespuestaLogistica,
    RespuestaPlata,
    RespuestaPulso,
)
from app.domain.enums import RolUsuario
from app.schemas.comun import Error

router = APIRouter(
    prefix="/api/bi",
    tags=["bi"],
    dependencies=[Depends(requiere_rol(RolUsuario.GERENTE_MEDICO))],
    responses={403: {"model": Error}, 422: {"model": Error}, 503: {"model": Error}},
)


def _filtros(
    anio: Annotated[list[Annotated[int, Field(ge=2000, le=2100)]] | None, Query()] = None,
    mes: Annotated[list[Annotated[int, Field(ge=1, le=12)]] | None, Query()] = None,
    grupo: Annotated[list[Annotated[str, Field(min_length=1, max_length=60)]] | None, Query()] = None,
    patologia_key: Annotated[list[Annotated[int, Field(ge=0)]] | None, Query()] = None,
    obra_social_key: Annotated[list[Annotated[int, Field(ge=0)]] | None, Query()] = None,
) -> Filtros:
    """Cada filtro se puede repetir (`?anio=2025&anio=2026`): varios valores del mismo filtro suman (OR)."""
    return Filtros(
        anios=tuple(sorted(set(anio or []))),
        meses=tuple(sorted(set(mes or []))),
        grupos=tuple(sorted(set(grupo or []))),
        patologia_keys=tuple(sorted(set(patologia_key or []))),
        obra_social_keys=tuple(sorted(set(obra_social_key or []))),
    )


FiltrosComunes = Annotated[Filtros, Depends(_filtros)]


@router.get("/filtros", response_model=RespuestaFiltros)
async def filtros(conn: ConexionDW) -> RespuestaFiltros:
    """Opciones de los selectores (sin la key 0, Sin dato)."""
    return RespuestaFiltros.model_validate(await consultas.filtros(conn))


@router.get("/pulso", response_model=RespuestaPulso)
async def pulso(conn: ConexionDW, f: FiltrosComunes) -> RespuestaPulso:
    corte = await consultas.corte(conn)
    kpis, series = await consultas.pulso(conn, f, corte)
    return RespuestaPulso.model_validate({"meta": consultas.meta(corte, f), "kpis": kpis, "series": series})


@router.get("/cuellos", response_model=RespuestaCuellos)
async def cuellos(
    conn: ConexionDW,
    f: FiltrosComunes,
    nivel: NivelCuellos = "etapa",
    etapa: Annotated[str | None, Query(max_length=30)] = None,
) -> RespuestaCuellos:
    corte = await consultas.corte(conn)
    kpis, series = await consultas.cuellos(conn, f, corte, nivel, etapa)
    return RespuestaCuellos.model_validate(
        {"meta": consultas.meta(corte, f, nivel, etapa=etapa), "kpis": kpis, "series": series}
    )


@router.get("/plata", response_model=RespuestaPlata)
async def plata(
    conn: ConexionDW,
    f: FiltrosComunes,
    nivel: NivelPlata = "anio",
    anio_padre: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    trimestre_padre: Annotated[int | None, Query(ge=1, le=4)] = None,
) -> RespuestaPlata:
    corte = await consultas.corte(conn)
    kpis, series = await consultas.plata(conn, f, nivel, anio_padre, trimestre_padre, corte)
    meta = consultas.meta(corte, f, nivel, anio_padre=anio_padre, trimestre_padre=trimestre_padre)
    return RespuestaPlata.model_validate({"meta": meta, "kpis": kpis, "series": series})


@router.get("/logistica", response_model=RespuestaLogistica)
async def logistica(
    conn: ConexionDW,
    f: FiltrosComunes,
    nivel: NivelLogistica = "provincia",
    provincia: Annotated[str | None, Query(max_length=60)] = None,
) -> RespuestaLogistica:
    corte = await consultas.corte(conn)
    kpis, series = await consultas.logistica(conn, f, nivel, provincia)
    return RespuestaLogistica.model_validate(
        {"meta": consultas.meta(corte, f, nivel, provincia=provincia), "kpis": kpis, "series": series}
    )


@router.get("/diagnostico", response_model=RespuestaDiagnostico)
async def diagnostico(
    conn: ConexionDW,
    f: FiltrosComunes,
    nivel_patologia: NivelPatologia = "grupo",
    nivel_medico: NivelMedico = "especialidad",
) -> RespuestaDiagnostico:
    corte = await consultas.corte(conn)
    kpis, series = await consultas.diagnostico(conn, f, nivel_patologia, nivel_medico)
    nivel = {"patologia": nivel_patologia, "medico": nivel_medico}
    return RespuestaDiagnostico.model_validate(
        {"meta": consultas.meta(corte, f, nivel), "kpis": kpis, "series": series}
    )


@router.get("/diagnostico/estudios", response_model=RespuestaEstudiosPositividad)
async def estudios_positividad(
    conn: ConexionDW,
    f: FiltrosComunes,
    valor: Annotated[str, Query(min_length=1, max_length=120)],
    nivel_patologia: NivelPatologia = "grupo",
) -> RespuestaEstudiosPositividad:
    """Drill-down de Positividad: Estudios finalizados del grupo o la patología `valor` (hasta 500)."""
    corte = await consultas.corte(conn)
    estudios = await consultas.estudios_positividad(conn, f, nivel_patologia, valor)
    return RespuestaEstudiosPositividad.model_validate(
        {"meta": consultas.meta(corte, f, nivel_patologia, valor=valor), "estudios": estudios}
    )
