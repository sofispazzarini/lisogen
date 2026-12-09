from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import (
    ClasifVariante,
    EstadoEstudio,
    EstadoMuestra,
    EstadoTurno,
    ModalidadPago,
    TipoEstudio,
    TipoResultado,
)


class Esquema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Error(Esquema):
    code: str = Field(examples=["TRANSICION_INVALIDA"])
    message: str = Field(examples=["El Estudio no puede pasar de Creado a Pagado."])


class Ok(Esquema):
    ok: bool = True


class ExtraccionEntrada(Esquema):
    volumen_ml: Decimal = Field(gt=0, le=Decimal("99.99"), decimal_places=2, examples=["5.00"])
    centro_id: int | None = Field(default=None, description="Si se manda, tiene que ser el Centro del Turno.")


class ExtraccionSalida(Esquema):
    muestra_id: int
    nro_extraccion: int
    estado_turno: str
    creada: bool = Field(description="False si el Turno ya tenía la Muestra (aviso repetido).")


class Opcion(Esquema):
    id: int
    nombre: str


class Concepto(Esquema):
    concept_id: int
    termino: str


class PersonaResumen(Esquema):
    id: int
    nombre_completo: str


class EstudioResumen(Esquema):
    id: int
    codigo: str
    tipo: TipoEstudio
    estado: EstadoEstudio
    estado_etiqueta: str
    urgente: bool
    created_at: datetime
    paciente: PersonaResumen
    medico_tratante: PersonaResumen
    patologias: list[str]
    version: int


class HistorialItem(Esquema):
    estado_anterior: EstadoEstudio | None
    estado_nuevo: EstadoEstudio
    estado_etiqueta: str
    motivo: str | None
    actor: str
    created_at: datetime


class GenEstudio(Esquema):
    simbolo: str
    origen: str
    patologia: str | None


class PresupuestoSalida(Esquema):
    id: int
    cantidad_genes: int
    monto_base_usd: Decimal
    modalidad: ModalidadPago
    obra_social: str | None
    cobertura_pct: Decimal
    descuento_cupon_usd: Decimal
    cupon_codigo: str | None
    monto_a_pagar_usd: Decimal
    monto_obra_social_usd: Decimal
    pagado: bool
    emitido_at: datetime


class TurnoSalida(Esquema):
    id: int
    estado: EstadoTurno
    inicio: datetime
    centro_id: int
    centro_nombre: str
    centro_direccion: str
    orden_extraccion_url: str | None
    consentimiento_url: str | None


ClasificacionApigen = Literal["patogenica", "probablemente_patogenica", "vus", "benigna"]
CopiasVariante = Literal[1, 2]
FaseVariantes = Literal["CIS", "TRANS"]


class VarianteResultado(Esquema):
    gen: str
    nomenclatura: str
    clasificacion: ClasifVariante
    hallazgo_secundario: bool
    clasificacion_apigen: ClasificacionApigen | None = None
    copias: CopiasVariante | None = None
    fase: FaseVariantes | None = None


class EvaluacionPatologia(Esquema):
    patologia_id: int | None = None
    nombre: str
    codigo: str | None
    grupo_id: str | None
    resultado: Literal["POSITIVO", "PORTADOR", "NEGATIVO", "NO_EVALUABLE"]
    motivo: str | None = None
    genes_evaluados: list[str] = Field(default_factory=list)
    sin_resolver_por_vus: bool = False


class GenNoEvaluable(Esquema):
    gen: str
    motivo: str


class HallazgoApigen(Esquema):
    gen: str
    hgvs_c: str
    clasificacion: ClasificacionApigen
    condicion: str
    herencia: str
    copias: int


class EvaluacionSecundaria(Esquema):
    estado: Literal["COMPLETA", "PARCIAL", "NO_CONCLUYENTE"]
    hallazgos: list[HallazgoApigen]
    no_evaluables: list[GenNoEvaluable]


class ResultadoDetallado(Esquema):
    formato: Literal["LOCAL", "POR_PATOLOGIA"]
    patologias: list[EvaluacionPatologia] = Field(default_factory=list)
    secundarios: EvaluacionSecundaria | None = None
    variantes: list[VarianteResultado] = Field(default_factory=list)


class DiscrepanciaClasificacion(Esquema):
    gen: str
    nomenclatura: str
    clasificacion: ClasifVariante
    clasificacion_apigen: ClasificacionApigen


class ConflictoResultadoSalida(Error):
    huella: str | None = None
    diferencias: list[DiscrepanciaClasificacion] = Field(default_factory=list)


class ResultadoSalida(Esquema):
    tipo: TipoResultado | None
    formato: Literal["HISTORICO", "LOCAL", "POR_PATOLOGIA"] = "HISTORICO"
    patologias: list[EvaluacionPatologia] = Field(default_factory=list)
    secundarios: EvaluacionSecundaria | None = None
    confirmado_at: datetime
    variantes: list[VarianteResultado]
    pdf_url: str | None


class MuestraEstudio(Esquema):
    """Última Muestra del Estudio. `volumen_bajo`: menos de 2 ml, sigue su curso pero puede llegar mal a
    Corea; si pasa, el Administrativo pide una nueva extracción (SUPUESTO S42)."""

    nro_extraccion: int
    volumen_ml: Decimal
    volumen_bajo: bool
    estado: EstadoMuestra


class EstudioDetalle(EstudioResumen):
    evalua_hallazgos_secundarios: bool
    estudio_origen_codigo: str | None
    inasistencias: int
    genes: list[GenEstudio]
    historial: list[HistorialItem]
    presupuesto: PresupuestoSalida | None
    turno: TurnoSalida | None
    tiene_resultado: bool
    rechazo_motivo: str | None
    reautorizacion_pendiente: bool
    muestra: MuestraEstudio | None = None


class Aviso(Esquema):
    id: int
    asunto: str
    cuerpo: str
    estudio_id: int | None
    leida: bool
    created_at: datetime


class CentroSalida(Esquema):
    id: int
    nombre: str
    direccion: str
    provincia: str
    latitud: Decimal
    longitud: Decimal
