"""Claves de dimensión de cada Estudio, compartidas por fact_paso_estado y fact_estudio."""

from dataclasses import dataclass

from app.domain.enums import ModalidadPago
from app.etl import etiquetas as et
from app.etl.dimensiones import OBRA_SOCIAL_PARTICULAR_KEY, Mapas
from app.etl.fuente import Fila, Fuente


@dataclass(frozen=True)
class ClavesEstudio:
    estudio_id: int
    codigo: str
    paciente_key: int
    medico_key: int
    patologia_key: int
    obra_social_key: int
    centro_key: int
    perfil_key: int


def _obra_social_key(e: Fila, mapas: Mapas) -> int:
    if e["presupuesto_id"] is None:
        return 0  # sin presupuesto todavía no se sabe cómo se paga
    if e["modalidad"] == ModalidadPago.PARTICULAR or e["obra_social_id"] is None:
        return OBRA_SOCIAL_PARTICULAR_KEY
    return mapas.obra_social.get(e["obra_social_id"], 0)


def _sospechas(fuente: Fuente) -> tuple[dict[tuple[int, int], str], dict[int, str]]:
    """tipo_sospecha por (paciente, patología) y la última por paciente (las filas vienen por created_at)."""
    por_patologia: dict[tuple[int, int], str] = {}
    por_paciente: dict[int, str] = {}
    for d in fuente.diagnosticos:
        por_patologia[(d["paciente_id"], d["patologia_id"])] = d["tipo_sospecha"]
        por_paciente[d["paciente_id"]] = d["tipo_sospecha"]
    return por_patologia, por_paciente


def claves_por_estudio(fuente: Fuente, mapas: Mapas) -> dict[int, ClavesEstudio]:
    por_patologia, por_paciente = _sospechas(fuente)
    claves: dict[int, ClavesEstudio] = {}
    for e in fuente.estudios:
        sospecha = por_patologia.get((e["paciente_id"], e["patologia_id"])) or por_paciente.get(
            e["paciente_id"]
        )
        perfil = (
            et.TIPO_ESTUDIO[e["tipo"]],
            et.PRIORIDAD[bool(e["urgente"])],
            et.TIPO_SOSPECHA[sospecha] if sospecha else et.SIN_DATO,
            et.RESULTADO[e["resultado"]] if e["resultado"] else et.SIN_RESULTADO,
        )
        claves[e["id"]] = ClavesEstudio(
            estudio_id=e["id"],
            codigo=e["codigo"],
            paciente_key=mapas.paciente.get(e["paciente_id"], 0),
            medico_key=mapas.medico.get(e["medico_tratante_id"], 0),
            patologia_key=mapas.patologia.get(e["patologia_id"], 0),
            obra_social_key=_obra_social_key(e, mapas),
            centro_key=mapas.centro.get(e["centro_id"], 0),
            perfil_key=mapas.perfil.get(perfil, 0),
        )
    return claves
