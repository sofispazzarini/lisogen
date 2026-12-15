"""`/api/bi`: tablero de BI del Gerente Médico. Lee el DW (`lisogen_dw`) con el rol bi_reader y sólo agrega.

Los niveles son Literal (FastAPI responde 422 a cualquier otro valor) y eligen columnas fijas en
app/bi/consultas.py; los filtros van como parámetros enlazados."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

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
    RespuestaEtl,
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
    anio: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    patologia_key: Annotated[int | None, Query(ge=0)] = None,
    obra_social_key: Annotated[int | None, Query(ge=0)] = None,
) -> Filtros:
    return Filtros(anio=anio, patologia_key=patologia_key, obra_social_key=obra_social_key)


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


@router.get("/etl", response_model=RespuestaEtl)
async def etl(conn: ConexionDW) -> RespuestaEtl:
    """Última corrida del ETL, para la pestaña "Cómo está hecho"."""
    return RespuestaEtl.model_validate(await consultas.etl(conn))
