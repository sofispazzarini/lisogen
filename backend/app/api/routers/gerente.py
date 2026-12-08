"""`/gerente`: E30 Dar de alta Patología, E31 Modificar Patología, E32 Generar Cupón,
E33 Asignar Cupón a Médico Tratante. El tablero de control quedó fuera del alcance (PO)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import Ints, Sesion, requiere_rol
from app.config import get_settings
from app.domain.enums import RolUsuario
from app.models import Usuario
from app.schemas.comun import Concepto, Error, Ok
from app.schemas.roles import (
    AsignarCuponesEntrada,
    CdssCambiarEstrategiaEntrada,
    CdssConfiguracionCompletaSalida,
    CdssConfiguracionSalida,
    CdssPatologiaSalida,
    CdssSaludSalida,
    CuponSalida,
    GenerarCuponesEntrada,
    MedicoSalida,
    PatologiaApigenAlta,
    PatologiaEntrada,
    PatologiaSalida,
)
from app.services import cdss, cupones, patologias, snomed

router = APIRouter(
    prefix="/gerente",
    tags=["gerente"],
    responses={403: {"model": Error}, 404: {"model": Error}, 409: {"model": Error}, 422: {"model": Error}},
)
Gerente = Annotated[Usuario, Depends(requiere_rol(RolUsuario.GERENTE_MEDICO))]


async def _patologia(session: Sesion, patologia_id: int) -> PatologiaSalida:
    return next(p for p in await patologias.listar(session) if p.id == patologia_id)


@router.get("/snomed", response_model=list[Concepto], summary="Buscar síntomas SNOMED (E30, E31)")
async def buscar_snomed(
    _: Gerente, session: Sesion, ints: Ints, q: Annotated[str, Query(min_length=2, max_length=60)]
) -> list[Concepto]:
    return [
        Concepto(concept_id=c.concept_id, termino=c.termino) for c in await snomed.buscar(session, ints, q)
    ]


@router.get("/patologias", response_model=list[PatologiaSalida], summary="Patologías")
async def listar_patologias(_: Gerente, session: Sesion) -> list[PatologiaSalida]:
    return await patologias.listar(session)


@router.post(
    "/patologias",
    response_model=PatologiaSalida,
    status_code=status.HTTP_201_CREATED,
    summary="Dar de alta Patología (E30)",
    responses={502: {"model": Error}, 503: {"model": Error}},
)
async def alta_patologia(
    datos: PatologiaApigenAlta, _: Gerente, session: Sesion, ints: Ints
) -> PatologiaSalida:
    patologia = await patologias.dar_de_alta(session, ints, datos)
    return await _patologia(session, patologia.id)


@router.put("/patologias/{patologia_id}", response_model=PatologiaSalida, summary="Modificar Patología (E31)")
async def modificar_patologia(
    patologia_id: int, datos: PatologiaEntrada, _: Gerente, session: Sesion
) -> PatologiaSalida:
    await patologias.modificar(session, patologia_id, datos)
    return await _patologia(session, patologia_id)


@router.get("/cupones", response_model=list[CuponSalida], summary="Cupones generados")
async def listar_cupones(_: Gerente, session: Sesion, ints: Ints) -> list[CuponSalida]:
    return await cupones.listar_todos(session, ints)


@router.post(
    "/cupones",
    response_model=list[CuponSalida],
    status_code=status.HTTP_201_CREATED,
    summary="Generar Cupones (E32)",
)
async def generar_cupones(
    datos: GenerarCuponesEntrada, gerente: Gerente, session: Sesion, ints: Ints
) -> list[CuponSalida]:
    nuevos = await cupones.generar(session, ints, gerente, datos.descuento_pct, datos.cantidad)
    ids = {c.id for c in nuevos}
    return [c for c in await cupones.listar_todos(session, ints) if c.id in ids]


@router.get("/medicos", response_model=list[MedicoSalida], summary="Médicos Tratantes (E33)")
async def medicos(_: Gerente, session: Sesion) -> list[MedicoSalida]:
    return await cupones.medicos(session)


@router.post("/cupones/asignar", response_model=Ok, summary="Asignar Cupones a Médico Tratante (E33)")
async def asignar_cupones(datos: AsignarCuponesEntrada, gerente: Gerente, session: Sesion, ints: Ints) -> Ok:
    await cupones.asignar_a_medico(session, ints, gerente, datos.cupon_ids, datos.medico_id)
    return Ok()


# --- CDSS (Módulo 4 · genExoma) ---------------------------------------------------------------


@router.get(
    "/cdss",
    response_model=CdssConfiguracionCompletaSalida,
    summary="Configuración, estrategias y estado del CDSS",
    responses={502: {"model": Error}},
)
async def ver_cdss(_: Gerente, ints: Ints) -> CdssConfiguracionCompletaSalida:
    return await cdss.configuracion_completa(ints, get_settings().cdss_modo)


@router.put(
    "/cdss/estrategia",
    response_model=CdssConfiguracionSalida,
    summary="Cambiar la estrategia del CDSS para todo el grupo",
    responses={502: {"model": Error}},
)
async def cambiar_estrategia_cdss(
    datos: CdssCambiarEstrategiaEntrada, _: Gerente, ints: Ints
) -> CdssConfiguracionSalida:
    return await cdss.cambiar_estrategia(ints, datos.estrategia)


@router.get(
    "/cdss/patologias",
    response_model=list[CdssPatologiaSalida],
    summary="Catálogo de patologías del CDSS (solo lectura)",
    responses={502: {"model": Error}},
)
async def catalogo_cdss(_: Gerente, ints: Ints) -> list[CdssPatologiaSalida]:
    return await cdss.catalogo(ints)


@router.get("/cdss/salud", response_model=CdssSaludSalida, summary="Estado de salud del CDSS (/health)")
async def salud_cdss(_: Gerente, ints: Ints) -> CdssSaludSalida:
    return await cdss.salud(ints)
