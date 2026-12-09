"""`/medico`: E2 Dar de alta Paciente, E3 Cargar Familiograma, E4 Dar de alta Estudio,
E5 Asignar Cupón a Paciente, E6 Solicitar Reanálisis e historial de la familia, S43 historias clínicas que
le compartieron otros Pacientes. Un Médico sólo ve a sus Pacientes y Estudios (y el historial de las
familias de sus Pacientes, SUPUESTO S41); de los demás, sólo lo que el Paciente le compartió."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status
from sqlalchemy import select

from app.api.deps import Ints, Sesion, ip_cliente, requiere_rol
from app.domain.enums import RolUsuario
from app.domain.errores import NoEncontrado
from app.models import Estudio, ObraSocial, Patologia, Usuario
from app.schemas.comun import Concepto, Error, EstudioDetalle, EstudioResumen, Ok, Opcion, ResultadoSalida
from app.schemas.roles import (
    AsignarCuponEntrada,
    BuscarEntrada,
    CdssDiagnosticoEntrada,
    CdssDiagnosticoSalida,
    CdssPatologiaSalida,
    CuponSalida,
    EstudioAlta,
    FamiliogramaEntrada,
    GenesSugeridos,
    HistoriaCompartida,
    HistoriaCompartidaResumen,
    HistorialFamilia,
    PacienteAlta,
    PacienteFicha,
    PacienteResumen,
    PatologiaSalida,
    ReanalisisEntrada,
    VincularFamiliaEntrada,
)
from app.services import (
    accesos,
    cdss,
    consultas,
    cupones,
    estudios,
    pacientes,
    patologias,
    resultados,
    snomed,
)
from app.services.comun import auditar

router = APIRouter(
    prefix="/medico",
    tags=["medico"],
    responses={403: {"model": Error}, 404: {"model": Error}, 409: {"model": Error}, 422: {"model": Error}},
)
Medico = Annotated[Usuario, Depends(requiere_rol(RolUsuario.MEDICO_TRATANTE))]


# --- Catálogos para los formularios -----------------------------------------------------------


@router.get("/snomed", response_model=list[Concepto], summary="Buscar síntomas SNOMED (E2)")
async def buscar_snomed(
    _: Medico, session: Sesion, ints: Ints, q: Annotated[str, Query(min_length=2, max_length=60)]
) -> list[Concepto]:
    return [
        Concepto(concept_id=c.concept_id, termino=c.termino) for c in await snomed.buscar(session, ints, q)
    ]


@router.get(
    "/patologias", response_model=list[PatologiaSalida], summary="Patologías con sus síntomas (E2, E4)"
)
async def listar_patologias(_: Medico, session: Sesion) -> list[PatologiaSalida]:
    return await patologias.listar(session)


@router.get("/obras-sociales", response_model=list[Opcion], summary="Obras Sociales (E2)")
async def obras_sociales(_: Medico, session: Sesion) -> list[Opcion]:
    return [
        Opcion(id=o.id, nombre=o.nombre)
        for o in await session.scalars(select(ObraSocial).order_by(ObraSocial.nombre))
    ]


@router.get(
    "/patologias/{patologia_id}/genes",
    response_model=GenesSugeridos,
    summary="Genes de la API de bioinformática (E4)",
    responses={502: {"model": Error}},
)
async def genes_sugeridos(patologia_id: int, _: Medico, session: Sesion, ints: Ints) -> GenesSugeridos:
    patologia = await session.get(Patologia, patologia_id)
    if patologia is None:
        raise NoEncontrado("Patología", "la")
    vinculada = patologia.apigen_codigo is not None
    genes = await estudios.genes_de_patologia(session, ints, patologia) if vinculada else []
    return GenesSugeridos(
        vinculada_apigen=vinculada,
        patologia_id=patologia.id,
        patologia=patologia.nombre,
        genes=[g.simbolo for g in genes],
        hallazgos_secundarios=await ints.bioinformatica.genes_hallazgos_secundarios(),
    )


# --- CDSS (Módulo 4 · genExoma) ---------------------------------------------------------------


@router.post(
    "/cdss/diagnostico",
    response_model=CdssDiagnosticoSalida,
    summary="Consultar sugerencia diagnóstica del CDSS",
    responses={502: {"model": Error}},
)
async def consultar_cdss(
    datos: CdssDiagnosticoEntrada, _: Medico, session: Sesion, ints: Ints
) -> CdssDiagnosticoSalida:
    """Devuelve la sugerencia del CDSS para una lista de códigos SNOMED (no reemplaza E2)."""
    return await cdss.sugerir_por_sintomas(session, ints, datos.sintomas)


@router.post(
    "/pacientes/{paciente_id}/cdss",
    response_model=CdssDiagnosticoSalida,
    summary="Consultar sugerencia del CDSS con los síntomas del Paciente",
    responses={502: {"model": Error}},
)
async def consultar_cdss_paciente(
    paciente_id: int, medico: Medico, session: Sesion, ints: Ints
) -> CdssDiagnosticoSalida:
    return await cdss.sugerir_para_paciente(session, ints, medico, paciente_id)


@router.get(
    "/cdss/patologias",
    response_model=list[CdssPatologiaSalida],
    summary="Catálogo de patologías del CDSS (solo lectura)",
    responses={502: {"model": Error}},
)
async def catalogo_cdss(_: Medico, ints: Ints) -> list[CdssPatologiaSalida]:
    return await cdss.catalogo(ints)


# --- Pacientes (E2, E3) -----------------------------------------------------------------------


@router.post(
    "/pacientes",
    response_model=PacienteResumen,
    status_code=status.HTTP_201_CREATED,
    summary="Dar de alta Paciente (E2)",
)
async def alta_paciente(datos: PacienteAlta, medico: Medico, session: Sesion, ints: Ints) -> PacienteResumen:
    """Valida el Diagnóstico (síntoma cardinal o dos secundarios) y envía las credenciales por mail.
    Si llegan `familiares`, carga también el Familiograma (E3)."""
    paciente = await pacientes.dar_de_alta_paciente(session, ints, medico, datos)
    return (await pacientes.buscar_pacientes(session, medico, paciente.dni))[0]


@router.post("/pacientes/buscar", response_model=list[PacienteResumen], summary="Buscar mis Pacientes")
async def buscar_pacientes(datos: BuscarEntrada, medico: Medico, session: Sesion) -> list[PacienteResumen]:
    """Por POST para que el DNI o el apellido buscados no queden en URLs ni logs."""
    return await pacientes.buscar_pacientes(session, medico, datos.texto)


@router.get(
    "/pacientes/{paciente_id}", response_model=PacienteFicha, summary="Ficha del Paciente con historial (E6)"
)
async def ficha_paciente(
    paciente_id: int, medico: Medico, session: Sesion, ints: Ints, request: Request
) -> PacienteFicha:
    paciente = await pacientes.paciente_del_medico(session, medico, paciente_id)
    return await pacientes.ficha(session, ints, medico, paciente, ip_cliente(request))


@router.post("/pacientes/{paciente_id}/familiograma", response_model=Ok, summary="Cargar Familiograma (E3)")
async def familiograma(
    paciente_id: int, datos: FamiliogramaEntrada, medico: Medico, session: Sesion, ints: Ints
) -> Ok:
    """Agrega familiares (si llegan) y genera de nuevo la imagen con el árbol completo."""
    paciente = await pacientes.paciente_del_medico(session, medico, paciente_id)
    await pacientes.cargar_familiograma(session, ints, medico, paciente, datos.familiares)
    return Ok()


@router.delete(
    "/pacientes/{paciente_id}/familiares/{familiar_id}",
    response_model=Ok,
    summary="Quitar un familiar",
    responses={404: {"model": Error}},
)
async def quitar_familiar(
    paciente_id: int, familiar_id: int, medico: Medico, session: Sesion, ints: Ints
) -> Ok:
    """Quita un familiar cargado por error y genera de nuevo el Familiograma (S47)."""
    paciente = await pacientes.paciente_del_medico(session, medico, paciente_id)
    await pacientes.quitar_familiar(session, ints, medico, paciente, familiar_id)
    return Ok()


@router.put("/pacientes/{paciente_id}/familia", response_model=Ok, summary="Vincular a una familia")
async def vincular_familia(
    paciente_id: int, datos: VincularFamiliaEntrada, medico: Medico, session: Sesion, request: Request
) -> Ok:
    """Une al Paciente a la familia de otro Paciente con su número (FAM-000123)."""
    paciente = await pacientes.paciente_del_medico(session, medico, paciente_id)
    await pacientes.vincular_familia(session, medico, paciente, datos.familia_codigo, ip_cliente(request))
    return Ok()


@router.get(
    "/familias/{familia_codigo}",
    response_model=HistorialFamilia,
    summary="Historial de la familia",
    responses={403: {"model": Error}, 404: {"model": Error}},
)
async def historial_familia(
    familia_codigo: Annotated[str, Path(pattern=r"^FAM-\d{6}$")],
    medico: Medico,
    session: Sesion,
    request: Request,
) -> HistorialFamilia:
    """Pacientes de la familia, sus Estudios y resultados, y los familiares declarados. Sólo si algún
    miembro está a cargo del Médico. La consulta queda en la auditoría."""
    return await pacientes.historial_familia(session, medico, familia_codigo, ip_cliente(request))


# --- Historias clínicas que me compartieron (S43) ----------------------------------------------


@router.get(
    "/historias-compartidas",
    response_model=list[HistoriaCompartidaResumen],
    summary="Historias clínicas que me compartieron (S43)",
)
async def historias_compartidas(medico: Medico, session: Sesion) -> list[HistoriaCompartidaResumen]:
    return await accesos.compartidas(session, medico)


@router.get(
    "/historias-compartidas/{paciente_id}",
    response_model=HistoriaCompartida,
    summary="Ver una historia clínica compartida (S43)",
)
async def ver_historia_compartida(
    paciente_id: int, medico: Medico, session: Sesion, request: Request
) -> HistoriaCompartida:
    """Resumen de historia clínica y síntomas, sólo lectura y sólo con un permiso vigente. Queda auditado."""
    return await accesos.ver_compartida(session, medico, paciente_id, ip_cliente(request))


# --- Estudios (E4, E6) ------------------------------------------------------------------------


@router.post(
    "/estudios",
    response_model=EstudioResumen,
    status_code=status.HTTP_201_CREATED,
    summary="Dar de alta Estudio (E4)",
    responses={502: {"model": Error}},
)
async def alta_estudio(datos: EstudioAlta, medico: Medico, session: Sesion, ints: Ints) -> EstudioResumen:
    estudio = await estudios.dar_de_alta_estudio(session, ints, medico, datos)
    return await consultas.resumen(session, estudio.id)


@router.get("/estudios", response_model=list[EstudioResumen], summary="Mis Estudios")
async def mis_estudios(medico: Medico, session: Sesion) -> list[EstudioResumen]:
    return await consultas.resumenes(session, Estudio.medico_tratante_id == medico.id)


@router.get(
    "/estudios/{estudio_id}", response_model=EstudioDetalle, summary="Detalle del Estudio con historial"
)
async def detalle_estudio(
    estudio_id: int, medico: Medico, session: Sesion, ints: Ints, request: Request
) -> EstudioDetalle:
    estudio = await estudios.estudio_del_medico(session, medico, estudio_id)
    auditar(session, medico.id, "VER_ESTUDIO", "estudio", estudio.id, ip_cliente(request))
    return await consultas.detalle(session, ints, estudio)


@router.post(
    "/estudios/{estudio_id}/reanalisis",
    response_model=EstudioResumen,
    status_code=status.HTTP_201_CREATED,
    summary="Solicitar Reanálisis (E6)",
    responses={502: {"model": Error}},
)
async def reanalisis(
    estudio_id: int, datos: ReanalisisEntrada, medico: Medico, session: Sesion, ints: Ints
) -> EstudioResumen:
    estudio = await estudios.solicitar_reanalisis(session, ints, medico, estudio_id, datos)
    return await consultas.resumen(session, estudio.id)


# --- Cupones (E5) -----------------------------------------------------------------------------


@router.get("/cupones", response_model=list[CuponSalida], summary="Mis Cupones (E5)")
async def mis_cupones(medico: Medico, session: Sesion, ints: Ints) -> list[CuponSalida]:
    return await cupones.del_medico(session, ints, medico)


@router.post("/cupones/{cupon_id}/asignar", response_model=Ok, summary="Asignar Cupón a Paciente (E5)")
async def asignar_cupon(
    cupon_id: int, datos: AsignarCuponEntrada, medico: Medico, session: Sesion, ints: Ints
) -> Ok:
    await cupones.asignar_a_paciente(session, ints, medico, cupon_id, datos.paciente_id)
    return Ok()


@router.get(
    "/estudios/{estudio_id}/resultado", response_model=ResultadoSalida, summary="Resultado del Estudio (E28)"
)
async def resultado(
    estudio_id: int, medico: Medico, session: Sesion, ints: Ints, request: Request
) -> ResultadoSalida:
    estudio = await estudios.estudio_del_medico(session, medico, estudio_id)
    return await resultados.resultado(session, ints, medico, estudio, ip_cliente(request))
