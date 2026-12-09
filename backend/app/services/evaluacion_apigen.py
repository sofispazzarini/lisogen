"""Prepara una evaluación sin inferir copias ni fase que no fueron registradas."""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errores import ErrorNegocio
from app.domain.reglas import puede_quedar_sin_resolver_por_vus
from app.integrations.apigen_api import ApigenNoDisponible
from app.integrations.ports import BioinformaticaPort
from app.models import Estudio, EstudioPatologia, Patologia
from app.schemas.comun import (
    EvaluacionPatologia,
    EvaluacionSecundaria,
    GenNoEvaluable,
    ResultadoDetallado,
    VarianteResultado,
)

RECESIVA = frozenset({"autosomica_recesiva", "recesiva"})
HERENCIAS = RECESIVA | {"ligada_al_x", "dominante", "autosomica_dominante"}


@dataclass(frozen=True)
class PedidoVariantes:
    variantes: list[str]
    motivo: str | None = None


def _pedido(variantes: list[VarianteResultado], herencia: str | None) -> PedidoVariantes:
    calificadas = [f"{v.gen}:{v.nomenclatura}" for v in variantes]
    if any(v.clasificacion_apigen is None for v in variantes):
        raise ApigenNoDisponible()
    patogenicas = [v for v in variantes if v.clasificacion_apigen == "patogenica"]
    if not patogenicas:
        return PedidoVariantes(calificadas)
    if herencia not in HERENCIAS:
        return PedidoVariantes([], "Apigen no informa una herencia compatible para esta evaluación.")
    if herencia not in RECESIVA:
        return PedidoVariantes(calificadas)

    if len({v.gen for v in patogenicas}) > 1:
        return PedidoVariantes([], "Apigen no documenta cómo evaluar copias afectadas en genes distintos.")
    if any(v.copias is None for v in patogenicas):
        return PedidoVariantes([], "Falta determinar cuántas copias están afectadas.")

    if len(patogenicas) == 1:
        variante = patogenicas[0]
        if variante.copias == 2:
            calificadas.append(f"{variante.gen}:{variante.nomenclatura}")
        return PedidoVariantes(calificadas)

    if len(patogenicas) != 2 or any(v.copias != 1 for v in patogenicas):
        return PedidoVariantes([], "Apigen no documenta cómo representar esta combinación de copias.")
    fase = patogenicas[0].fase
    if fase is None:
        return PedidoVariantes([], "Falta determinar si las variantes están en copias diferentes.")
    if fase == "CIS":
        # Apigen contaría dos copias si enviáramos juntas las dos variantes de la misma copia.
        misma_copia = patogenicas[1]
        calificadas.remove(f"{misma_copia.gen}:{misma_copia.nomenclatura}")
    return PedidoVariantes(calificadas)


async def patologias_del_estudio(session: AsyncSession, estudio_id: int) -> list[Patologia]:
    return list(
        await session.scalars(
            select(Patologia)
            .join(EstudioPatologia, EstudioPatologia.patologia_id == Patologia.id)
            .where(EstudioPatologia.estudio_id == estudio_id)
            .order_by(Patologia.id)
        )
    )


async def evaluar(
    catalogo: BioinformaticaPort,
    estudio: Estudio,
    patologias: list[Patologia],
    genes_solicitados: set[str],
    genes_secundarios: set[str],
    variantes: list[VarianteResultado],
    patologias_sin_resolver_por_vus: Collection[int] = (),
) -> ResultadoDetallado:
    marcadas_vus = set(patologias_sin_resolver_por_vus)
    patologia_ids = {p.id for p in patologias}
    if not marcadas_vus <= patologia_ids:
        raise ErrorNegocio(
            "PATOLOGIA_NO_ESTUDIADA",
            "Alguna patología marcada sin resolver por VUS no forma parte del Estudio.",
        )

    detalle = ResultadoDetallado(
        formato="POR_PATOLOGIA" if patologias else "LOCAL",
        variantes=variantes,
    )
    por_gen: dict[str, list[VarianteResultado]] = defaultdict(list)
    for variante in variantes:
        por_gen[variante.gen].append(variante)

    genes_principales: set[str] = set()
    codigos_base: list[str] = []
    herencias: dict[str | None, dict[str, str]] = {}
    for patologia in patologias:
        codigo, grupo = patologia.apigen_codigo, patologia.apigen_grupo_id
        evaluacion = EvaluacionPatologia(
            patologia_id=patologia.id,
            nombre=patologia.nombre,
            codigo=codigo,
            grupo_id=grupo,
            resultado="NO_EVALUABLE",
        )
        detalle.patologias.append(evaluacion)
        encontradas: list[VarianteResultado] = []
        if codigo is None:
            evaluacion.motivo = "Patología sin vincular a Apigen."
        else:
            genes = {g.upper() for g in await catalogo.genes_por_patologia(codigo=codigo, grupo_id=grupo)}
            genes_principales.update(genes)
            if grupo is None:
                codigos_base.append(codigo)
            evaluables = genes & genes_solicitados
            if not evaluables:
                evaluacion.motivo = "El estudio no tiene genes evaluables para esta patología."
            else:
                evaluacion.genes_evaluados = sorted(evaluables)
                encontradas = [v for gen in evaluacion.genes_evaluados for v in por_gen[gen]]
                if not encontradas:
                    evaluacion.resultado = "NEGATIVO"
                else:
                    if (
                        any(v.clasificacion_apigen == "patogenica" for v in encontradas)
                        and grupo not in herencias
                    ):
                        herencias[grupo] = await catalogo.herencias_patologias(grupo_id=grupo)
                    pedido = _pedido(encontradas, herencias.get(grupo, {}).get(codigo))
                    if pedido.motivo:
                        evaluacion.motivo = pedido.motivo
                    else:
                        evaluacion.resultado = await catalogo.resultado_diagnostico(
                            codigo=codigo, grupo_id=grupo, variantes=pedido.variantes
                        )
        if patologia.id in marcadas_vus:
            clasificaciones_bio = [v.clasificacion for v in encontradas if not v.hallazgo_secundario]
            if not puede_quedar_sin_resolver_por_vus(evaluacion.resultado, clasificaciones_bio):
                raise ErrorNegocio(
                    "PATOLOGIA_NO_ELEGIBLE_VUS",
                    f"{patologia.nombre} no puede marcarse sin resolver por VUS.",
                )
            evaluacion.sin_resolver_por_vus = True

    if estudio.evalua_hallazgos_secundarios:
        detalle.secundarios = await _evaluar_secundarios(
            catalogo, genes_secundarios - genes_principales, por_gen, codigos_base
        )
    return detalle


async def _evaluar_secundarios(
    catalogo: BioinformaticaPort,
    genes: set[str],
    por_gen: dict[str, list[VarianteResultado]],
    codigos_base: list[str],
) -> EvaluacionSecundaria:
    herencias = await catalogo.herencias_secundarios() if genes else {}
    evaluables: set[str] = set()
    no_evaluables = []
    pedido: list[str] = []
    for gen in sorted(genes):
        if gen not in herencias:
            no_evaluables.append(GenNoEvaluable(gen=gen, motivo="Gen ausente del catálogo ACMG de Apigen."))
            continue
        preparado = _pedido(por_gen[gen], herencias[gen])
        if preparado.motivo:
            no_evaluables.append(GenNoEvaluable(gen=gen, motivo=preparado.motivo))
            continue
        evaluables.add(gen)
        pedido.extend(preparado.variantes)
    hallazgos = (
        await catalogo.evaluar_secundarios(
            variantes=pedido,
            excluir_patologias=codigos_base,
        )
        if pedido
        else []
    )
    if any(h.gen not in evaluables or f"{h.gen}:{h.hgvs_c}" not in pedido for h in hallazgos):
        raise ApigenNoDisponible()
    return EvaluacionSecundaria(
        estado="NO_CONCLUYENTE" if not evaluables else "PARCIAL" if no_evaluables else "COMPLETA",
        hallazgos=hallazgos,
        no_evaluables=no_evaluables,
    )
