"""Respuestas de /api/bi. Todas las páginas comparten {meta, kpis, series}; cada serie tiene su fila tipada.

Montos en USD con 2 decimales, días con 1 decimal y tasas en porcentaje con 1 decimal (redondea el SQL)."""

from datetime import date

from pydantic import BaseModel

Valor = int | float | str | None


class Meta(BaseModel):
    corte: date | None  # fecha de corte de la última corrida del ETL (hora argentina)
    filtros: dict[str, int | str | list[int] | list[str] | None]
    nivel: str | dict[str, str] | None = None


class Kpi(BaseModel):
    id: str
    titulo: str
    valor: Valor
    unidad: str
    contexto: str | None = None


class RespuestaBase(BaseModel):
    meta: Meta
    kpis: list[Kpi]


# ---- /filtros


class OpcionPatologia(BaseModel):
    key: int
    etiqueta: str
    grupo: str


class OpcionObraSocial(BaseModel):
    key: int
    etiqueta: str  # nombre corto (ejes y selector cerrado)
    obra_social_completo: str
    tipo: str


class OpcionMes(BaseModel):
    key: int
    etiqueta: str


class RespuestaFiltros(BaseModel):
    anios: list[int]
    meses: list[OpcionMes]
    grupos: list[str]
    patologias: list[OpcionPatologia]
    obras_sociales: list[OpcionObraSocial]


# ---- /pulso


class FilaIngresos(BaseModel):
    mes: str
    ingresados: int
    finalizados: int
    parcial: bool = False  # mes del corte sin terminar


class FilaInternoExterno(BaseModel):
    trimestre: str
    dias_internos: float
    dias_externos: float


class FilaCajaMes(BaseModel):
    mes: str
    caja: float
    parcial: bool = False


class SeriesPulso(BaseModel):
    ingresos_finalizados: list[FilaIngresos]
    interno_externo: list[FilaInternoExterno]
    caja_mensual: list[FilaCajaMes]


class RespuestaPulso(RespuestaBase):
    series: SeriesPulso


# ---- /cuellos


class FilaDiasEstado(BaseModel):
    clave: str
    etiqueta: str
    responsable: str
    es_externo: bool
    orden: int
    n: int
    mediana: float
    p90: float


class FilaAbiertos(BaseModel):
    mes: str
    etapa: str
    cantidad: int
    parcial: bool = False


class FilaEstancado(BaseModel):
    codigo_estudio: str
    estado: str
    responsable: str
    dias: float
    obra_social: str  # nombre corto
    obra_social_completo: str
    patologia: str


class SeriesCuellos(BaseModel):
    dias_por_estado: list[FilaDiasEstado]
    abiertos_por_mes: list[FilaAbiertos]
    estancados: list[FilaEstancado]


class RespuestaCuellos(RespuestaBase):
    series: SeriesCuellos


# ---- /plata


class FilaCajaPeriodo(BaseModel):
    periodo: str
    tipo: str
    monto: float
    parcial: bool = False  # sólo en nivel mes


class FilaDeudaOS(BaseModel):
    obra_social: str
    obra_social_completo: str
    tramo: str
    orden_tramo: int
    monto: float


class FilaRechazoOS(BaseModel):
    obra_social: str
    obra_social_completo: str
    estudios: int
    rechazados: int
    reautorizados: int
    tasa: float | None


class FilaCuponesMedico(BaseModel):
    medico: str
    cantidad: int
    monto: float


class SeriesPlata(BaseModel):
    caja: list[FilaCajaPeriodo]
    deuda_por_os: list[FilaDeudaOS]
    rechazo_por_os: list[FilaRechazoOS]
    cupones_por_medico: list[FilaCuponesMedico]


class RespuestaPlata(RespuestaBase):
    series: SeriesPlata


# ---- /logistica


class FilaMapa(BaseModel):
    centro: str
    provincia: str
    lat: float
    lng: float
    estudios: int
    reextracciones: int
    tasa: float | None


class FilaReextraccion(BaseModel):
    clave: str
    etiqueta: str
    estudios: int
    reextracciones: int
    tasa: float | None


class FilaInasistencias(BaseModel):
    centro: str
    inasistencias: int
    turnos: int
    tasa: float | None


class SeriesLogistica(BaseModel):
    mapa: list[FilaMapa]
    reextracciones: list[FilaReextraccion]
    inasistencias_por_centro: list[FilaInasistencias]


class RespuestaLogistica(RespuestaBase):
    series: SeriesLogistica


# ---- /diagnostico


class FilaPositividad(BaseModel):
    etiqueta: str
    finalizados: int
    positivos: int
    tasa: float | None


class FilaSospecha(BaseModel):
    tipo_sospecha: str
    finalizados: int
    positivos: int
    tasa: float | None


class FilaDerivacion(BaseModel):
    etiqueta: str
    estudios: int
    total: int
    pct: float | None


class SeriesDiagnostico(BaseModel):
    positividad: list[FilaPositividad]
    por_sospecha: list[FilaSospecha]
    derivaciones: list[FilaDerivacion]


class RespuestaDiagnostico(RespuestaBase):
    series: SeriesDiagnostico


class FilaEstudioPositividad(BaseModel):
    codigo_estudio: str
    patologia: str
    positivo: bool
    tiene_vus: bool
    medico: str
    obra_social: str
    fecha_resultado: date | None


class RespuestaEstudiosPositividad(BaseModel):
    meta: Meta
    estudios: list[FilaEstudioPositividad]
