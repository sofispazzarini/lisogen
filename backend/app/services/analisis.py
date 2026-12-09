"""E27 Tomar Estudio para análisis y E28 Cargar Variantes (Resultado)."""

import hashlib
import json

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import EstadoEstudio, OrigenGen, RolUsuario, TipoArchivo, TipoResultado
from app.domain.errores import Conflicto, DiscrepanciaResultado, ErrorNegocio, NoEncontrado, SinPermiso
from app.domain.reglas import tipo_resultado
from app.integrations.pdf import generar_pdf
from app.integrations.ports import VarianteExterna
from app.integrations.registro import Integraciones
from app.models import (
    DatosCrudos,
    Estudio,
    EstudioGen,
    Gen,
    Paciente,
    Resultado,
    ResultadoVariante,
    Usuario,
    Variante,
)
from app.schemas.comun import EstudioResumen, Opcion, ResultadoDetallado, VarianteResultado
from app.schemas.roles import EstudioAnalisis, ResultadoEntrada, VarianteCatalogo
from app.services import consultas, evaluacion_apigen, reevaluaciones
from app.services.comun import ahora, guardar_archivo, url_archivo
from app.services.estudios import obtener_estudio
from app.services.transiciones import transicionar


async def pendientes(session: AsyncSession) -> list[EstudioResumen]:
    """E27 ep. 2: los Estudios Urgentes (Pompe < 4 meses) primero, después por antigüedad."""
    return await consultas.resumenes(
        session,
        Estudio.estado == EstadoEstudio.EN_ANALISIS_BIOINFORMATICA,
        orden=[Estudio.urgente.desc(), Estudio.created_at, Estudio.id],
    )


async def mis_estudios(session: AsyncSession, bio: Usuario) -> list[EstudioResumen]:
    return await consultas.resumenes(
        session,
        Estudio.estado == EstadoEstudio.EN_ANALISIS,
        Estudio.bioinformatico_id == bio.id,
        orden=[Estudio.urgente.desc(), Estudio.tomado_at],
    )


async def tomar(session: AsyncSession, bio: Usuario, estudio_id: int, version: int) -> Estudio:
    """E27: lock optimista con `estudio.version`. Si otro Bioinformático lo tomó antes → 409."""
    estudio = await obtener_estudio(session, estudio_id)
    ya_tomado = Conflicto("ESTUDIO_YA_TOMADO", "Otro Bioinformático ya tomó este Estudio.")
    if estudio.estado != EstadoEstudio.EN_ANALISIS_BIOINFORMATICA or estudio.version != version:
        raise ya_tomado
    estudio.bioinformatico_id, estudio.tomado_at = bio.id, ahora()
    try:
        await transicionar(session, estudio, EstadoEstudio.EN_ANALISIS, bio, "Tomado para análisis")
    except Conflicto as e:
        if e.code == "ESTUDIO_MODIFICADO":
            raise ya_tomado from e
        raise
    return estudio


async def _mio_en_analisis(session: AsyncSession, bio: Usuario, estudio_id: int) -> Estudio:
    estudio = await obtener_estudio(session, estudio_id)
    if estudio.estado not in (EstadoEstudio.EN_ANALISIS_BIOINFORMATICA, EstadoEstudio.EN_ANALISIS):
        raise NoEncontrado("Estudio")
    if estudio.estado == EstadoEstudio.EN_ANALISIS and estudio.bioinformatico_id != bio.id:
        raise SinPermiso("Ese Estudio lo está analizando otro Bioinformático.")
    return estudio


async def para_analisis(
    session: AsyncSession, ints: Integraciones, bio: Usuario, estudio_id: int
) -> EstudioAnalisis:
    estudio = await _mio_en_analisis(session, bio, estudio_id)
    exoma_id = (
        estudio.estudio_origen_id or estudio.id
    )  # el Reanálisis usa los datos crudos del exoma original
    crudos = await session.scalar(select(DatosCrudos).where(DatosCrudos.estudio_id == exoma_id))
    origen = await session.get(Estudio, estudio.estudio_origen_id) if estudio.estudio_origen_id else None
    patologias = await evaluacion_apigen.patologias_del_estudio(session, estudio.id)
    base = await consultas.resumen(session, estudio.id)
    return EstudioAnalisis(
        **base.model_dump(),
        genes=await consultas.genes_del_estudio(session, estudio.id),
        patologias_estudio=[Opcion(id=p.id, nombre=p.nombre) for p in patologias],
        estudio_origen_codigo=origen.codigo if origen else None,
        datos_crudos_url=await url_archivo(session, ints, crudos.archivo_id) if crudos else None,
        tomado_por_mi=estudio.bioinformatico_id == bio.id,
    )


async def _gen_del_estudio(session: AsyncSession, estudio: Estudio, simbolo: str) -> tuple[Gen, EstudioGen]:
    fila = (
        await session.execute(
            select(Gen, EstudioGen)
            .join(EstudioGen, EstudioGen.gen_id == Gen.id)
            .where(EstudioGen.estudio_id == estudio.id, Gen.simbolo == simbolo.upper())
        )
    ).first()
    if fila is None:
        raise ErrorNegocio("GEN_NO_SOLICITADO", f"El gen {simbolo.upper()} no está en el Estudio.")
    return fila[0], fila[1]


async def variantes_de_gen(
    session: AsyncSession,
    ints: Integraciones,
    bio: Usuario,
    estudio_id: int,
    simbolo: str,
    *,
    texto: str = "",
    limite: int = 50,
    offset: int = 0,
) -> list[VarianteCatalogo]:
    estudio = await _mio_en_analisis(session, bio, estudio_id)
    gen, _ = await _gen_del_estudio(session, estudio, simbolo)
    externas = await ints.para_estudio(estudio.id).bioinformatica.variantes_por_gen(
        gen=gen.simbolo, texto=texto, limite=limite, offset=offset
    )
    return [
        VarianteCatalogo(
            nomenclatura=v.nomenclatura, id_externo=v.id_externo, clasificacion_apigen=v.clasificacion
        )
        for v in externas
    ]


async def _guardar_variantes(
    session: AsyncSession, seleccionadas: dict[tuple[int, str], VarianteExterna]
) -> dict[tuple[int, str], Variante]:
    if not seleccionadas:
        return {}
    await session.execute(
        insert(Variante)
        .values(
            [
                {
                    "gen_id": gen_id,
                    "nomenclatura": nombre,
                    "id_externo": seleccionadas[gen_id, nombre].id_externo,
                }
                for gen_id, nombre in sorted(seleccionadas)
            ]
        )
        .on_conflict_do_nothing(index_elements=[Variante.gen_id, Variante.nomenclatura])
    )
    variantes = await session.scalars(
        select(Variante).where(tuple_(Variante.gen_id, Variante.nomenclatura).in_(seleccionadas))
    )
    return {(v.gen_id, v.nomenclatura): v for v in variantes}


_CONCLUSION = {
    TipoResultado.POSITIVO: "Se identificaron variantes patogénicas compatibles con la sospecha clínica.",
    TipoResultado.NEGATIVO: "No se identificaron variantes patogénicas en los genes analizados.",
    TipoResultado.NO_CONCLUYENTE: "Se identificaron variantes de significado incierto. "
    "Se sugiere correlación clínica y estudio de familiares.",
}


_EQUIVALENCIA_APIGEN = {
    "PATOGENICA": "patogenica",
    "SIGNIFICADO_INCIERTO": "vus",
    "BENIGNA": "benigna",
}


def _verificar_discrepancias(
    estudio_id: int,
    datos: ResultadoEntrada,
    variantes: list[VarianteResultado],
    ids_externos: list[str],
) -> None:
    diferencias = [
        {
            "gen": v.gen,
            "nomenclatura": v.nomenclatura,
            "clasificacion": v.clasificacion.value,
            "clasificacion_apigen": v.clasificacion_apigen,
        }
        for v in variantes
        if v.clasificacion_apigen is not None
        and v.clasificacion_apigen != _EQUIVALENCIA_APIGEN[v.clasificacion.value]
    ]
    if not diferencias:
        return
    evidencia = json.dumps(
        [
            estudio_id,
            [v.model_dump(mode="json") for v in variantes],
            ids_externos,
            datos.fases,
            sorted(set(datos.patologias_sin_resolver_por_vus)),
        ],
        sort_keys=True,
    )
    huella = hashlib.sha256(evidencia.encode()).hexdigest()
    if datos.aceptar_discrepancias != huella:
        raise DiscrepanciaResultado(huella, diferencias)


def _lineas_informe(detalle: ResultadoDetallado, tipo: TipoResultado | None) -> list[str]:
    if tipo is not None:
        lineas = [f"Conclusión local de LisoGen: {tipo.value.replace('_', ' ')}", _CONCLUSION[tipo]]
    else:
        lineas = ["Evaluación por patología"]
        if all(p.resultado == "NO_EVALUABLE" for p in detalle.patologias):
            lineas.append("No se pudo evaluar ninguna de las patologías.")
        for p in detalle.patologias:
            resultado = p.resultado.replace("_", " ").capitalize()
            extra = f". {p.motivo}" if p.motivo else ""
            if p.sin_resolver_por_vus:
                extra += " (sin resolver por VUS)"
            lineas.append(f"  - {p.nombre}: {resultado}{extra}")
    secundarios = detalle.secundarios
    if secundarios is not None:
        lineas += ["", "Hallazgos secundarios"]
        if secundarios.estado == "NO_CONCLUYENTE":
            lineas.append("Evaluación no concluyente por falta de datos.")
        elif secundarios.estado == "PARCIAL":
            lineas.append("Evaluación parcial.")
        elif not secundarios.hallazgos:
            lineas.append("Sin hallazgos.")
        for h in secundarios.hallazgos:
            lineas.append(f"  - {h.gen} {h.hgvs_c}: {h.condicion}. {h.herencia}, {h.copias} copia(s).")
        for g in secundarios.no_evaluables:
            lineas.append(f"  - {g.gen}: No evaluable. {g.motivo}")
    return lineas


async def confirmar_resultado(
    session: AsyncSession, ints: Integraciones, bio: Usuario, estudio_id: int, datos: ResultadoEntrada
) -> Resultado:
    """E28: registra las Variantes y su clasificación, genera el PDF del Resultado y avisa al Médico
    Tratante y al Paciente. Sin Variantes → NEGATIVO (excepción de E28)."""
    estudio = await obtener_estudio(session, estudio_id, para_actualizar=True)
    if estudio.estado not in (EstadoEstudio.EN_ANALISIS, EstadoEstudio.FINALIZADO):
        raise Conflicto("ESTUDIO_NO_EN_ANALISIS", "Primero tenés que tomar el Estudio.")
    if estudio.bioinformatico_id != bio.id or bio.rol != RolUsuario.BIOINFORMATICO:
        raise SinPermiso("Ese Estudio lo está analizando otro Bioinformático.")
    if estudio.estado == EstadoEstudio.FINALIZADO:
        confirmado = await session.scalar(select(Resultado).where(Resultado.estudio_id == estudio.id))
        if confirmado is not None:
            return confirmado
    if estudio.estado != EstadoEstudio.EN_ANALISIS:
        raise Conflicto("ESTUDIO_NO_EN_ANALISIS", "Primero tenés que tomar el Estudio.")
    catalogo = ints.para_estudio(estudio.id).bioinformatica
    seleccionadas: dict[tuple[int, str], VarianteExterna] = {}
    variantes_por_clave: dict[tuple[int, str], VarianteResultado] = {}
    for entrada in datos.variantes:
        gen, eg = await _gen_del_estudio(session, estudio, entrada.gen)
        clave = (gen.id, entrada.nomenclatura)
        if clave in seleccionadas:
            raise ErrorNegocio(
                "VARIANTE_REPETIDA", f"La Variante {entrada.gen} {entrada.nomenclatura} está repetida."
            )
        externa = await catalogo.variante_exacta(gen=gen.simbolo, nomenclatura=entrada.nomenclatura)
        if externa is None:
            raise ErrorNegocio(
                "VARIANTE_DESCONOCIDA",
                f"La API de bioinformática no informa la Variante {entrada.nomenclatura} en {gen.simbolo}.",
            )
        seleccionadas[clave] = externa
        variantes_por_clave[clave] = VarianteResultado(
            gen=gen.simbolo,
            nomenclatura=entrada.nomenclatura,
            clasificacion=entrada.clasificacion,
            clasificacion_apigen=externa.clasificacion,
            hallazgo_secundario=eg.origen == OrigenGen.HALLAZGO_SECUNDARIO,
            copias=entrada.copias,
            fase=datos.fases.get(gen.simbolo),
        )

    variantes = list(variantes_por_clave.values())
    _verificar_discrepancias(estudio.id, datos, variantes, [v.id_externo for v in seleccionadas.values()])
    genes = await consultas.genes_del_estudio(session, estudio.id)
    patologias = await evaluacion_apigen.patologias_del_estudio(session, estudio.id)
    secundarios = {g.simbolo for g in genes if g.origen == OrigenGen.HALLAZGO_SECUNDARIO.value}
    analizados = [g.simbolo for g in genes if g.simbolo not in secundarios]
    detalle = await evaluacion_apigen.evaluar(
        catalogo,
        estudio,
        patologias,
        {g.simbolo for g in genes},
        secundarios,
        variantes,
        patologias_sin_resolver_por_vus=datos.patologias_sin_resolver_por_vus,
    )
    tipo = (
        None
        if patologias
        else tipo_resultado(v.clasificacion for v in variantes if not v.hallazgo_secundario)
    )
    momento = ahora()
    resultado = Resultado(
        estudio_id=estudio.id,
        tipo=tipo,
        confirmado_por=bio.id,
        confirmado_at=momento,
        detalle=detalle.model_dump(mode="json"),
    )
    guardadas = await _guardar_variantes(session, seleccionadas)
    session.add(resultado)
    await session.flush()
    session.add_all(
        ResultadoVariante(
            resultado_id=resultado.id,
            variante_id=guardadas[clave].id,
            clasificacion=v.clasificacion,
            hallazgo_secundario=v.hallazgo_secundario,
        )
        for clave, v in variantes_por_clave.items()
    )

    paciente = await session.get(Paciente, estudio.paciente_id)
    assert paciente is not None
    lineas = [
        f"Estudio: {estudio.codigo} ({estudio.tipo.value.title()})",
        f"Paciente: {paciente.nombre_completo} - DNI {paciente.dni}",
        f"Genes analizados: {', '.join(analizados)}",
        "",
        *_lineas_informe(detalle, tipo),
        "",
        "Variantes identificadas:" if variantes else "Variantes identificadas: ninguna.",
    ]
    for v in variantes:
        clasificacion = v.clasificacion.value.lower().replace("_", " ")
        linea = f"  - {v.gen} {v.nomenclatura}: Bioinformático {clasificacion}"
        if v.clasificacion_apigen is not None:
            linea += f" / Apigen {v.clasificacion_apigen.replace('_', ' ')}"
        if v.copias is not None:
            linea += f" / Copias: {v.copias}"
        if v.fase is not None:
            linea += f" / Fase: {v.fase}"
        lineas.append(linea)
    lineas += [
        "",
        f"Informe confirmado por {bio.nombre_completo} el {ahora().astimezone().strftime('%d/%m/%Y')}.",
        "Este informe debe ser interpretado por el Médico Tratante.",
    ]
    pdf = generar_pdf("Resultado del Estudio genético", lineas)
    resultado.pdf_id = (
        await guardar_archivo(
            session,
            ints,
            tipo=TipoArchivo.RESULTADO_PDF,
            nombre=f"resultado-{estudio.codigo}.pdf",
            mime="application/pdf",
            contenido=pdf,
            subido_por=bio.id,
            limpiar_al_revertir=True,
        )
    ).id
    await reevaluaciones.programar_si_corresponde(session, estudio, detalle, momento)
    await transicionar(session, estudio, EstadoEstudio.FINALIZADO, bio, "Resultado disponible")
    return resultado
