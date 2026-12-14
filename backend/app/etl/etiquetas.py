"""Textos legibles para los valores de los enums que se muestran en el DW."""

from app.domain.enums import TipoEstudio, TipoResultado, TipoSospecha

SIN_DATO = "Sin dato"
SIN_RESULTADO = "Sin resultado"

TIPO_ESTUDIO: dict[str, str] = {
    TipoEstudio.EXOMA: "Exoma",
    TipoEstudio.REANALISIS: "Reanálisis",
}

PRIORIDAD: dict[bool, str] = {False: "Normal", True: "Urgente"}

TIPO_SOSPECHA: dict[str, str] = {
    TipoSospecha.CLINICA: "Clínica",
    TipoSospecha.FAMILIAR: "Familiar",
}

RESULTADO: dict[str, str] = {
    TipoResultado.POSITIVO: "Positivo",
    TipoResultado.NEGATIVO: "Negativo",
    TipoResultado.NO_CONCLUYENTE: "No concluyente",
}

# Si el enum suma un valor nuevo, el ETL falla al importar en vez de cargar un código crudo.
for _enum, _mapa in ((TipoEstudio, TIPO_ESTUDIO), (TipoSospecha, TIPO_SOSPECHA), (TipoResultado, RESULTADO)):
    _faltan = {v.value for v in _enum} - _mapa.keys()
    if _faltan:
        raise RuntimeError(f"Falta etiqueta para {_enum.__name__}: {sorted(_faltan)}")
