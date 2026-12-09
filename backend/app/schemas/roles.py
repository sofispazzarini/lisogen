"""Schemas de entrada/salida de los casos de uso por rol."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BeforeValidator, EmailStr, Field, StringConstraints, model_validator

from app.domain.enums import (
    ClasifVariante,
    ConceptoMov,
    EstadoCupon,
    EstadoEstudio,
    EstadoLote,
    EstadoMuestra,
    EstadoParada,
    EstadoReaut,
    LadoFamiliar,
    ModalidadPago,
    Parentesco,
    TipoEstudio,
    TipoResultado,
    TipoSospecha,
)
from app.schemas.comun import (
    CentroSalida,
    ClasificacionApigen,
    Concepto,
    CopiasVariante,
    Esquema,
    EstudioResumen,
    EvaluacionPatologia,
    FaseVariantes,
    GenEstudio,
    Opcion,
)

SimboloGen = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9-]{2,15}$")
]
TextoCorto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
# Se normaliza antes de validar: el Médico puede tipear "fam-000123 "
CodigoFamilia = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^FAM-\d{6}$"),
]

# --- Médico Tratante (E2–E6) ------------------------------------------------------------------


_CON_LADO = frozenset(
    {Parentesco.ABUELO, Parentesco.ABUELA, Parentesco.TIO, Parentesco.TIA, Parentesco.PRIMO, Parentesco.PRIMA}
)


class FamiliarEntrada(Esquema):
    parentesco: Parentesco
    nombre: TextoCorto
    apellido: TextoCorto
    lado: LadoFamiliar | None = Field(
        default=None, description="Obligatorio para abuelos, tíos y primos; vacío para el resto."
    )
    sintomas: str | None = Field(default=None, max_length=500)
    patologia_diagnosticada_id: int | None = None

    @model_validator(mode="after")
    def _lado_segun_parentesco(self) -> "FamiliarEntrada":
        if self.parentesco in _CON_LADO and self.lado is None:
            raise ValueError("indicá si es del lado materno o paterno")
        if self.parentesco not in _CON_LADO and self.lado is not None:
            raise ValueError("el lado sólo corresponde a abuelos, tíos y primos")
        return self


class DiagnosticoEntrada(Esquema):
    patologia_id: int
    tipo_sospecha: TipoSospecha


class PacienteAlta(Esquema):
    dni: Annotated[str, StringConstraints(pattern=r"^\d{7,8}$")]
    nombre: TextoCorto
    apellido: TextoCorto
    fecha_nacimiento: date
    telefono: str = Field(min_length=6, max_length=30, pattern=r"^[0-9 +()-]+$")
    email: EmailStr = Field(description="Mail del Paciente, o de un padre o madre si es menor de edad.")
    obra_social_id: int | None = None
    nro_afiliado: str | None = Field(default=None, max_length=40)
    resumen_historia_clinica: str = Field(min_length=1, max_length=4000)
    sintomas: list[int] = Field(min_length=1, description="concept_id SNOMED CT")
    diagnosticos: list[DiagnosticoEntrada] = Field(min_length=1)
    familiares: list[FamiliarEntrada] = Field(default_factory=list)
    familia_codigo: CodigoFamilia | None = Field(
        default=None,
        description="Número de familia de otro Paciente (FAM-000123) para vincularlo. Vacío: familia nueva.",
    )


class FamiliogramaEntrada(Esquema):
    familiares: list[FamiliarEntrada] = Field(
        default_factory=list, description="Familiares nuevos. Vacío: regenera la imagen con los ya cargados."
    )


class BuscarEntrada(Esquema):
    texto: str = Field(default="", max_length=100)


class PacienteResumen(Esquema):
    id: int
    dni: str
    nombre_completo: str
    fecha_nacimiento: date
    obra_social: str | None
    cantidad_estudios: int


class DiagnosticoSalida(Esquema):
    patologia_id: int
    patologia: str
    tipo_sospecha: TipoSospecha


class FamiliarSalida(Esquema):
    id: int
    parentesco: Parentesco
    nombre: str
    apellido: str | None
    lado: LadoFamiliar | None
    sintomas: str | None
    patologia_diagnosticada: str | None


class AdvertenciaSalida(Esquema):
    codigo: str
    mensaje: str


class MedicoAltaSalida(Esquema):
    nombre: str
    matricula: str


class CambioPacienteSalida(Esquema):
    """Un cambio en la ficha o los familiares: quién, cuándo y qué. El alta se informa aparte."""

    fecha: datetime
    autor: str
    accion: str
    detalle: str | None


class PacienteFicha(Esquema):
    id: int
    familia_codigo: str
    dni: str
    nombre: str
    apellido: str
    fecha_nacimiento: date
    telefono: str
    email_contacto: str
    es_menor_al_alta: bool
    fecha_alta: datetime
    medico_alta: MedicoAltaSalida
    obra_social: str | None
    nro_afiliado: str | None
    resumen_historia_clinica: str
    sintomas: list[Concepto]
    diagnosticos: list[DiagnosticoSalida]
    familiares: list[FamiliarSalida]
    familiograma_url: str | None
    familiograma_mime: str | None = Field(
        description="image/svg+xml, o application/pdf si es anterior a la API"
    )
    familiograma_advertencias: list[AdvertenciaSalida]
    historial: list[CambioPacienteSalida]
    estudios: list[EstudioResumen]


class VincularFamiliaEntrada(Esquema):
    familia_codigo: CodigoFamilia


class EstudioFamilia(Esquema):
    codigo: str
    tipo: TipoEstudio
    estado: EstadoEstudio
    estado_etiqueta: str
    patologias: list[str]
    resultado: TipoResultado | None
    formato_resultado: Literal["HISTORICO", "LOCAL", "POR_PATOLOGIA"] | None = None
    evaluaciones: list[EvaluacionPatologia] = Field(default_factory=list)
    created_at: datetime


class MiembroFamilia(Esquema):
    """Un Paciente de la familia. Sin datos de contacto ni DNI. `paciente_id` sólo viene si el Médico
    puede abrir su ficha (lo dio de alta o tiene Estudios suyos)."""

    paciente_id: int | None
    nombre_completo: str
    fecha_nacimiento: date
    estudios: list[EstudioFamilia]
    familiares_declarados: list[FamiliarSalida]


class HistorialFamilia(Esquema):
    familia_codigo: str
    miembros: list[MiembroFamilia]


class EstudioAlta(Esquema):
    paciente_id: int
    patologia_ids: list[int] = Field(min_length=1)
    genes_manuales: list[SimboloGen] = Field(default_factory=list, max_length=50)
    evalua_hallazgos_secundarios: bool = False


class ReanalisisEntrada(Esquema):
    patologia_ids: list[int] = Field(default_factory=list)
    genes_manuales: list[SimboloGen] = Field(default_factory=list, max_length=50)


class GenesSugeridos(Esquema):
    vinculada_apigen: bool
    patologia_id: int
    patologia: str
    genes: list[str]
    hallazgos_secundarios: list[str]


class PatologiaSalida(Esquema):
    id: int
    nombre: str
    es_pompe: bool
    sintoma_cardinal: Concepto
    secundarios: list[Concepto]
    genes: list[str]


class CuponSalida(Esquema):
    id: int
    codigo: str
    descuento_pct: int
    estado: EstadoCupon
    medico: str | None
    paciente: str | None
    vence_at: datetime | None
    qr_url: str | None


class AsignarCuponEntrada(Esquema):
    paciente_id: int


# --- Paciente (E7–E14) ------------------------------------------------------------------------


class PagoSalida(Esquema):
    referencia: str
    monto_usd: Decimal


class TurnoEntrada(Esquema):
    estudio_id: int
    centro_id: int
    inicio: datetime


class Slot(Esquema):
    inicio: datetime
    libre: bool


class AgendaDia(Esquema):
    fecha: date
    habil: bool
    slots: list[Slot]


class ChatEntrada(Esquema):
    """El Chatbot acepta de 1 a 1000 caracteres, sin datos personales. `conversacion_id` es el que
    devolvió la respuesta anterior; sin él se abre una conversación nueva."""

    pregunta: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    conversacion_id: str | None = Field(default=None, max_length=200)


class ChatMensajeSalida(Esquema):
    id: int
    pregunta: str
    respuesta: str | None
    created_at: datetime
    conversacion_id: str | None = None
    tipo: str | None = None


# --- Administrativo (E16–E22) -----------------------------------------------------------------


class PresupuestoPrevio(Esquema):
    cantidad_genes: int
    monto_base_usd: Decimal
    modalidad: ModalidadPago
    obra_social: str | None
    cobertura_pct: Decimal
    monto_obra_social_usd: Decimal
    monto_a_pagar_usd: Decimal


class RechazoEntrada(Esquema):
    motivo: str = Field(min_length=3, max_length=500)


class AutorizacionEntrada(Esquema):
    """Cuerpo opcional de la Autorización (E17). Sólo con una decisión judicial pendiente."""

    porcentaje: Decimal | None = Field(
        default=None,
        gt=0,
        le=100,
        decimal_places=2,
        description="Cobertura que fija la decisión judicial, si es distinta de la del Presupuesto.",
    )


class ReautorizacionSalida(Esquema):
    id: int
    estudio_id: int
    estudio_codigo: str
    paciente: str
    estado: EstadoReaut
    created_at: datetime
    cobertura_pct: Decimal = Field(description="Cobertura del Presupuesto antes de la decisión judicial")
    decision_judicial_url: str | None


class MuestraSalida(Esquema):
    id: int
    estudio_id: int
    estudio_codigo: str
    paciente: str
    nro_extraccion: int
    volumen_ml: Decimal
    volumen_bajo: bool = Field(description="Menos de 2 ml: sigue su curso, pero puede llegar mal a Corea")
    estado: EstadoMuestra
    centro: str
    tomada_at: datetime
    lote_codigo: str | None


class UbicacionMuestra(Esquema):
    muestra_id: int
    estado: EstadoMuestra
    latitud: Decimal
    longitud: Decimal
    descripcion: str
    transportista: str | None
    actualizada_at: datetime | None


class LoteSalida(Esquema):
    id: int
    codigo: str
    estado: EstadoLote
    incluye_urgente: bool
    cantidad_muestras: int
    estudios: list[str]
    sellado_at: datetime | None
    retiro_programado_at: datetime | None
    fedex_confirmado_at: datetime | None
    seguimiento_url: str | None
    csv_url: str | None
    autorizacion_url: str | None


class RetiroEntrada(Esquema):
    fecha_hora: datetime


class ReextraccionEntrada(Esquema):
    motivo: Literal["DESNATURALIZADA", "MALA_CALIDAD"] = "DESNATURALIZADA"
    detalle: str | None = Field(default=None, max_length=500)


class MovimientoSalida(Esquema):
    id: int
    created_at: datetime
    concepto: ConceptoMov
    monto_usd: Decimal
    estudio_codigo: str
    obra_social: str | None


class RegistroFinanciero(Esquema):
    movimientos: list[MovimientoSalida]
    total_pacientes_usd: Decimal
    total_obras_sociales_usd: Decimal
    total_perdidas_usd: Decimal


# --- Transportista (E23–E25) ------------------------------------------------------------------


class ParadaSalida(Esquema):
    id: int
    posicion: int
    estado: EstadoParada
    centro: CentroSalida
    muestras_listas: int
    recogido_at: datetime | None


class DestinoSalida(Esquema):
    """Destino del recorrido: el Laboratorio Central, donde terminan todas las Órdenes del Día."""

    nombre: str
    direccion: str
    latitud: Decimal
    longitud: Decimal


class OrdenDelDiaSalida(Esquema):
    id: int
    fecha: date
    provincia: str
    paradas: list[ParadaSalida]
    destino: DestinoSalida
    muestras_en_camino: int
    llegada_lab_at: datetime | None


class PosicionEntrada(Esquema):
    latitud: Decimal = Field(ge=-90, le=90)
    longitud: Decimal = Field(ge=-180, le=180)


class LlegadaSalida(Esquema):
    recibidas: int
    volumen_bajo: list[str] = Field(
        description="Estudios cuya Muestra llegó con menos de 2 ml: entran al Lote igual (aviso)"
    )
    lotes_sellados: list[str]
    lote_en_formacion: str | None


# --- Bioinformático (E27, E28) ----------------------------------------------------------------


class TomarEntrada(Esquema):
    version: int


class VarianteCatalogo(Esquema):
    nomenclatura: str
    id_externo: str | None
    clasificacion_apigen: ClasificacionApigen | None = None


class VarianteEntrada(Esquema):
    gen: SimboloGen
    nomenclatura: str = Field(min_length=3, max_length=120)
    clasificacion: ClasifVariante
    copias: CopiasVariante | None = None


class ResultadoEntrada(Esquema):
    variantes: list[VarianteEntrada] = Field(default_factory=list, max_length=100)
    fases: dict[SimboloGen, FaseVariantes] = Field(default_factory=dict, max_length=100)
    patologias_sin_resolver_por_vus: list[int] = Field(default_factory=list, max_length=50)
    aceptar_discrepancias: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class EstudioAnalisis(EstudioResumen):
    genes: list[GenEstudio]
    patologias_estudio: list[Opcion] = Field(default_factory=list)
    estudio_origen_codigo: str | None
    datos_crudos_url: str | None
    tomado_por_mi: bool


# --- Gerente Médico (E30–E33) -----------------------------------------------------------------


class PatologiaEntrada(Esquema):
    nombre: TextoCorto
    sintoma_cardinal_id: int
    secundarios_ids: list[int] = Field(min_length=2)
    es_pompe: bool = False


class PatologiaApigenAlta(PatologiaEntrada):
    apigen_codigo: Annotated[
        str,
        BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
        StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9_-]{0,39}$"),
    ]
    genes: list[SimboloGen] = Field(min_length=1)
    herencia: Literal["autosomica_recesiva", "ligada_al_x"]


class GenerarCuponesEntrada(Esquema):
    descuento_pct: int = Field(ge=1, le=100)
    cantidad: int = Field(ge=1, le=100)


class AsignarCuponesEntrada(Esquema):
    cupon_ids: list[int] = Field(min_length=1)
    medico_id: int


class MedicoSalida(Esquema):
    id: int
    nombre_completo: str
    matricula: str
    cupones_disponibles: int


# --- Acceso a la historia clínica (S43) ----------------------------------------------------


class MedicoOpcion(Esquema):
    id: int
    nombre_completo: str
    matricula: str
    especialidades: list[str]


class AccesoEntrada(Esquema):
    medico_id: int


class AccesoSalida(Esquema):
    id: int
    medico_id: int
    medico: str
    matricula: str
    otorgado_at: datetime


class HistoriaCompartidaResumen(Esquema):
    paciente_id: int
    paciente: str
    fecha_nacimiento: date
    otorgado_at: datetime


class HistoriaCompartida(Esquema):
    paciente_id: int
    nombre: str
    apellido: str
    fecha_nacimiento: date
    resumen_historia_clinica: str
    sintomas: list[Concepto]
    otorgado_at: datetime


# --- CDSS (Módulo 4 · genExoma) ---------------------------------------------------------------

EstrategiaCdss = Literal["MAYOR_CANTIDAD_SINTOMAS", "MAYOR_CANTIDAD_CARDINALES", "MENOR_DIFERENCIA"]
SnomedCodigoCdss = Annotated[int, Field(ge=100_000, le=999_999_999_999_999_999)]


class CdssDiagnosticoEntrada(Esquema):
    sintomas: list[SnomedCodigoCdss] = Field(
        min_length=1, max_length=100, description="Códigos SNOMED CT (6 a 18 dígitos)."
    )


class CdssPatologiaSugeridaSalida(Esquema):
    codigo: str
    nombre: str
    patologia_id: int | None = None


class CdssPuestoRankingSalida(Esquema):
    codigo: str
    puntaje: int
    cardinales_coincidentes: int
    sintomas_coincidentes: int


class CdssDiagnosticoSalida(Esquema):
    compatible: bool
    estrategia: EstrategiaCdss
    patologias: list[CdssPatologiaSugeridaSalida]
    ranking: list[CdssPuestoRankingSalida]
    mensaje: str | None = None


class CdssSintomaSalida(Esquema):
    snomed_codigo: str
    termino: str
    es_cardinal: bool


class CdssPatologiaSalida(Esquema):
    codigo: str
    nombre: str
    sintomas: list[CdssSintomaSalida]


class CdssEstrategiaInfoSalida(Esquema):
    codigo: EstrategiaCdss
    descripcion: str


class CdssSaludSalida(Esquema):
    disponible: bool
    status: str
    db: str
    detalle: str | None = None


class CdssConfiguracionSalida(Esquema):
    cliente: str
    estrategia: EstrategiaCdss


class CdssConfiguracionCompletaSalida(Esquema):
    modo: Literal["mock", "api"]
    cliente: str
    estrategia: EstrategiaCdss
    estrategias: list[CdssEstrategiaInfoSalida]
    salud: CdssSaludSalida


class CdssCambiarEstrategiaEntrada(Esquema):
    estrategia: EstrategiaCdss
