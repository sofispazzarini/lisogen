"""Puertos de las integraciones externas. Cada uno tiene un adaptador mock determinístico (mock.py)
y toda llamada queda registrada en `integracion_log` (registro.py)."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from app.schemas.comun import ClasificacionApigen, HallazgoApigen

ResultadoDiagnostico = Literal["POSITIVO", "PORTADOR", "NEGATIVO"]


@dataclass(frozen=True)
class VarianteExterna:
    nomenclatura: str
    id_externo: str
    clasificacion: ClasificacionApigen | None = None


SexoFamiliograma = Literal["hombre", "mujer", "no_identificado"]
ReglaSospecha = Literal["desactivada", "un_cardinal_o_dos_secundarios"]


@dataclass(frozen=True)
class CodigoNombre:
    """Síntoma o diagnóstico con el código del catálogo provisorio de la API (por ejemplo `SIM-FABRY`)."""

    codigo: str
    nombre: str


@dataclass(frozen=True)
class PersonaFamiliograma:
    """Una persona del payload de la API de familiograma. `parentesco` es el código 0–15 del catálogo
    (0 = el paciente). La arma sólo `familiograma_mapeo`."""

    parentesco: int
    nombre: str
    apellido: str
    sexo: SexoFamiliograma = "no_identificado"
    edad: float | None = None
    fallecido: bool = False
    sintomas: tuple[CodigoNombre, ...] = ()
    diagnosticos: tuple[CodigoNombre, ...] = ()


@dataclass(frozen=True)
class Advertencia:
    codigo: str
    mensaje: str


@dataclass(frozen=True)
class Familiograma:
    """Imagen generada: SVG ya decodificado (y saneado) más los avisos de la API."""

    contenido: bytes
    mime: str
    advertencias: tuple[Advertencia, ...] = ()


@dataclass(frozen=True)
class ParentescoCatalogo:
    id: int
    parentesco: str


@dataclass(frozen=True)
class DetalleError:
    ruta: str
    mensaje: str


class ErrorFamiliograma(Exception):
    """La API de familiograma rechazó el pedido o no respondió.

    `status`: código HTTP (0 si no hubo respuesta). `codigo`: el `error.codigo` de la API. `detalles`: en un
    422, un elemento por problema (`ruta` como `personas.2.parentesco`). El mensaje nunca incluye datos de
    las personas ni la clave."""

    def __init__(
        self, mensaje: str, *, status: int = 0, codigo: str = "", detalles: tuple[DetalleError, ...] = ()
    ) -> None:
        super().__init__(mensaje)
        self.status = status
        self.codigo = codigo
        self.detalles = detalles


@dataclass(frozen=True)
class ConceptoSnomed:
    concept_id: int
    termino: str


@dataclass(frozen=True)
class CuponExterno:
    codigo: str


class ErrorCupones(Exception):
    """La API de Cupones rechazó el pedido o no respondió.

    `status`: código HTTP (0 si no hubo respuesta). `incierto`: no hubo respuesta (timeout, 5xx), así que
    la operación pudo haberse aplicado igual; hay que consultar `GET /cupones` antes de repetirla."""

    def __init__(self, mensaje: str, *, status: int = 0, incierto: bool = False) -> None:
        super().__init__(mensaje)
        self.status = status
        self.incierto = incierto


EstadoRetiroFedex = Literal["PROGRAMADO", "RETIRADO"]


@dataclass(frozen=True)
class RetiroFedex:
    id: str
    url_seguimiento: str


@dataclass(frozen=True)
class Punto:
    latitud: Decimal
    longitud: Decimal


@dataclass(frozen=True)
class Parada:
    id: int
    punto: Punto


class BioinformaticaPort(Protocol):
    async def genes_por_patologia(self, *, codigo: str, grupo_id: str | None = None) -> list[str]: ...

    async def alta_patologia(
        self, *, grupo_id: str, codigo: str, nombre: str, genes: list[str], herencia: str
    ) -> None: ...
    async def genes_hallazgos_secundarios(self) -> list[str]: ...
    async def variantes_por_gen(
        self, *, gen: str, texto: str = "", limite: int = 50, offset: int = 0
    ) -> list[VarianteExterna]: ...
    async def variante_exacta(self, *, gen: str, nomenclatura: str) -> VarianteExterna | None: ...

    async def herencias_patologias(self, *, grupo_id: str | None) -> dict[str, str]: ...

    async def herencias_secundarios(self) -> dict[str, str]: ...

    async def resultado_diagnostico(
        self, *, codigo: str, grupo_id: str | None, variantes: list[str]
    ) -> ResultadoDiagnostico: ...

    async def evaluar_secundarios(
        self, *, variantes: list[str], excluir_patologias: list[str]
    ) -> list[HallazgoApigen]: ...


@dataclass(frozen=True)
class SolicitudExterna:
    """Solicitud de cobertura en la API de Obras Sociales. Las URLs de simulación son las que la API
    entrega para hacer de Obra Social (autorizar o rechazar); `estado` es el que informó la API."""

    id: str
    estado: str
    url_autorizar: str | None
    url_rechazar: str | None


class ErrorObraSocial(Exception):
    """La API de Obras Sociales rechazó el pedido o no respondió.

    `status`: código HTTP (0 si no hubo respuesta). `codigo`: el `error.codigo` de la API (por ejemplo
    ESTADO_INVALIDO). `incierto`: no hubo respuesta, así que la operación pudo haberse aplicado igual."""

    def __init__(self, mensaje: str, *, status: int = 0, codigo: str = "", incierto: bool = False) -> None:
        super().__init__(mensaje)
        self.status = status
        self.codigo = codigo
        self.incierto = incierto


class ObrasSocialesPort(Protocol):
    async def cobertura(self, *, codigo_obra_social: str, cantidad_genes: int) -> Decimal:
        """Porcentaje de cobertura (0 a 100) de la Obra Social."""
        ...

    async def solicitar(
        self, *, codigo_obra_social: str, paciente_nombre: str, fecha: date, referencia: str
    ) -> SolicitudExterna:
        """Crea la solicitud de cobertura de un Estudio (queda pendiente)."""
        ...

    async def autorizar(
        self, *, solicitud: SolicitudExterna, porcentaje: Decimal | None = None
    ) -> SolicitudExterna:
        """Simula que la Obra Social autoriza. `porcentaje` sólo se manda al resolver una demanda."""
        ...

    async def rechazar(self, *, solicitud: SolicitudExterna, motivo: str) -> SolicitudExterna:
        """Simula que la Obra Social rechaza."""
        ...

    async def presentar_demanda(
        self, *, solicitud: SolicitudExterna, nombre_archivo: str, contenido: bytes
    ) -> SolicitudExterna:
        """Carga la decisión judicial (PDF, hasta 5 MB) de una solicitud rechazada."""
        ...


class FamiliogramaPort(Protocol):
    async def generar(
        self, *, personas: list[PersonaFamiliograma], regla_sospecha: ReglaSospecha = "desactivada"
    ) -> Familiograma:
        """Arma la imagen del árbol completo. Exactamente una persona con parentesco 0."""
        ...

    async def parentescos(self) -> list[ParentescoCatalogo]:
        """Catálogo de los 16 códigos de parentesco (`id`, etiqueta)."""
        ...


class ErrorSnomed(Exception):
    """La API de síntomas SNOMED CT rechazó el pedido o no respondió (`status` 0 si no hubo respuesta)."""

    def __init__(self, mensaje: str, *, status: int = 0) -> None:
        super().__init__(mensaje)
        self.status = status


class SnomedPort(Protocol):
    async def buscar(self, *, texto: str, limite: int = 20) -> list[ConceptoSnomed]: ...


class CuponesPort(Protocol):
    """API de Cupones de Exoma Care: generar → asignar al médico → asignar al paciente → canjear."""

    async def generar(self, *, gerente_id: int, descuento_pct: int, cantidad: int) -> list[CuponExterno]: ...
    async def asignar_a_medico(self, *, gerente_id: int, medico_id: int, codigo: str) -> None: ...
    async def asignar_a_paciente(self, *, medico_id: int, paciente_id: int, codigo: str) -> None: ...
    async def canjear(self, *, paciente_id: int, codigo: str) -> None: ...
    async def fue_canjeado(self, *, codigo: str) -> bool:
        """Consulta (`GET /cupones`) si la API ya tiene el Cupón como usado. Sirve para recuperar un canje
        cuyo resultado se perdió (timeout) sin repetir la escritura."""
        ...


class FedexPort(Protocol):
    async def programar_retiro(self, *, fecha_hora: datetime, lugar: str) -> RetiroFedex: ...

    async def consultar_retiro(self, *, retiro_id: str) -> EstadoRetiroFedex: ...


class MinisterioSaludPort(Protocol):
    async def autorizar_lote(self, *, codigo_lote: str, csv: bytes) -> bytes: ...


class OptimizacionRutasPort(Protocol):
    async def ordenar_paradas(
        self, *, origen: Punto, paradas: list[Parada], destino: Punto | None = None
    ) -> list[int]:
        """Orden de visita. `origen` y `destino` (por defecto, el mismo origen) quedan fijos."""
        ...


@dataclass(frozen=True)
class RespuestaChat:
    """`tipo`: respuesta | fuera_de_alcance | derivar_medico | sin_informacion. En los cuatro casos
    se muestra el texto tal cual."""

    respuesta: str
    conversacion_id: str | None
    tipo: str


class ErrorChatbot(Exception):
    """El Chatbot rechazó el pedido o no respondió.

    `status`: código HTTP (0 si no hubo respuesta). `detalle`: el `detail` que mandó el servicio (sirve
    para mostrar tal cual el aviso de 503). `reintentar_en`: segundos que pidió esperar (429)."""

    def __init__(
        self, mensaje: str, *, status: int = 0, detalle: str = "", reintentar_en: int | None = None
    ) -> None:
        super().__init__(mensaje)
        self.status = status
        self.detalle = detalle
        self.reintentar_en = reintentar_en


class ChatbotPort(Protocol):
    async def responder(self, *, pregunta: str, conversacion_id: str | None = None) -> RespuestaChat: ...


class MailPort(Protocol):
    async def enviar(
        self, *, destinatario: str, asunto: str, cuerpo: str, clave: str | None = None
    ) -> str | None:
        """`clave` identifica el aviso para reintentar sin duplicar (API de Notificaciones).
        Devuelve el id del aviso en la API, si el adaptador lo tiene."""
        ...


class StoragePort(Protocol):
    """MinIO privado. Nunca se exponen claves: sólo URLs firmadas de corta duración."""

    async def guardar(self, *, clave: str, contenido: bytes, mime: str) -> None: ...
    async def eliminar(self, *, clave: str) -> None: ...
    async def leer(self, *, clave: str) -> bytes: ...
    async def url_firmada(self, *, clave: str, nombre_descarga: str) -> str: ...


EstrategiaCdss = Literal["MAYOR_CANTIDAD_SINTOMAS", "MAYOR_CANTIDAD_CARDINALES", "MENOR_DIFERENCIA"]


@dataclass(frozen=True)
class SintomaCdss:
    snomed_codigo: str
    termino: str
    es_cardinal: bool


@dataclass(frozen=True)
class PatologiaCdss:
    codigo: str
    nombre: str
    sintomas: tuple[SintomaCdss, ...]


@dataclass(frozen=True)
class PatologiaSugeridaCdss:
    codigo: str
    nombre: str


@dataclass(frozen=True)
class PuestoRankingCdss:
    codigo: str
    puntaje: int
    cardinales_coincidentes: int
    sintomas_coincidentes: int


@dataclass(frozen=True)
class DiagnosticoCdss:
    compatible: bool
    estrategia: EstrategiaCdss
    patologias: tuple[PatologiaSugeridaCdss, ...]
    ranking: tuple[PuestoRankingCdss, ...]
    mensaje: str | None = None


@dataclass(frozen=True)
class EstrategiaInfoCdss:
    codigo: EstrategiaCdss
    descripcion: str


@dataclass(frozen=True)
class ConfiguracionCdss:
    cliente: str
    estrategia: EstrategiaCdss


@dataclass(frozen=True)
class SaludCdss:
    disponible: bool
    status: str
    db: str
    detalle: str | None = None


class ErrorCdss(Exception):
    """El servicio CDSS rechazó el pedido o no respondió (`status` 0 si no hubo respuesta)."""

    def __init__(
        self,
        mensaje: str,
        *,
        status: int = 0,
        codigo: str = "",
        detalle: str = "",
        detalles: tuple[DetalleError, ...] = (),
    ) -> None:
        super().__init__(mensaje)
        self.status = status
        self.codigo = codigo
        self.detalle = detalle
        self.detalles = detalles


class CdssPort(Protocol):
    """API de soporte a la decisión clínica (Módulo 4 · genExoma)."""

    async def diagnosticar(self, *, sintomas: list[str]) -> DiagnosticoCdss: ...
    async def patologias(self) -> list[PatologiaCdss]: ...
    async def estrategias(self) -> list[EstrategiaInfoCdss]: ...
    async def configuracion(self) -> ConfiguracionCdss: ...
    async def cambiar_estrategia(self, *, estrategia: EstrategiaCdss) -> ConfiguracionCdss: ...
    async def salud(self) -> SaludCdss: ...
