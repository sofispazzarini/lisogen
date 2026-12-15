"""`python -m app.seed bi`: ~600 Estudios con fechas escalonadas (2025-01 a 2026-12) para el DW de BI.

Sólo corre contra la base `lisogen_bi` (sobre el seed de grabación: catálogos y personal). Inserta directo
con los modelos y timestamps explícitos: los services ponen la hora actual. Cada Estudio se simula como un
recorrido de la máquina de estados (`app.domain.estados.TRANSICIONES`) y se valida cada transición.

Es reproducible (`random.Random(2026)`) y se puede correr de nuevo: borra lo que marcó la corrida anterior
(Pacientes y Médicos con mail `@seed-bi.lisogen.invalid`, Cupones `BI-`, Archivos `seed-bi/`, Variantes
`SEED-BI-`) y lo recrea. Ninguna fecha pasa del 2026-12-13 (el corte del ETL es el 2026-12-14 a las 00:00)."""

import asyncio
import hashlib
import math
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import security
from app.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.domain.enums import (
    ClasifVariante,
    ConceptoMov,
    EstadoCupon,
    EstadoMuestra,
    EstadoReaut,
    EstadoTurno,
    ModalidadPago,
    MotivoReextraccion,
    Parentesco,
    ResultadoOS,
    RolUsuario,
    TipoArchivo,
    TipoEstudio,
    TipoResultado,
    TipoSospecha,
)
from app.domain.enums import EstadoEstudio as E
from app.domain.estados import TRANSICIONES
from app.domain.reglas import TZ_AR, calcular_presupuesto
from app.models import (
    Archivo,
    AutorizacionObraSocial,
    CentroExtraccion,
    Cupon,
    DiagnosticoPresuntivo,
    Especialidad,
    Estudio,
    EstudioEstadoHistorial,
    EstudioPatologia,
    Familiar,
    IntentoMercadoPago,
    MovimientoFinanciero,
    Muestra,
    ObraSocial,
    Paciente,
    Pago,
    Patologia,
    PatologiaGen,
    Presupuesto,
    ProfesionalEspecialidad,
    ProfesionalMedico,
    Resultado,
    ResultadoVariante,
    SolicitudReautorizacion,
    SolicitudReextraccion,
    Turno,
    Usuario,
    Variante,
)
from app.seed.datos import PASSWORD_DEMO

SEMILLA = 2026
MARCA = "seed-bi.lisogen.invalid"
LIMITE = datetime(2026, 12, 13, 23, 0, tzinfo=TZ_AR)  # ningún evento después; el corte es el 14 a las 00:00
CORTE = datetime(2026, 12, 14, tzinfo=TZ_AR)
PRIMER_ALTA = date(2025, 1, 2)
ULTIMA_ALTA = date(2026, 12, 10)

N_PACIENTES = 450
N_EXOMAS = 570
N_REANALISIS = 30  # 5 % de 600
N_FAMILIAS = 40
N_TRABADOS_POR_PAGAR = 4
N_TRABADOS_PENDIENTE = 4
N_CINCO_INASISTENCIAS = 3
DIAS_SIEMPRE_EN_CURSO = 30  # altas de los últimos 30 días quedan en curso al corte

PATOLOGIAS_PESO = {"Pompe": 30, "Fabry": 30, "Gaucher": 15, "MPS 1": 12, "ASMD": 13}
OBRAS_SOCIALES_EXTRA = [("OSDE", "OSDE"), ("Swiss Medical", "SWISS")]
OS_PESO = {"IOMA": 25, "MEDIFE": 12, "OSPACP": 10, "OSDE": 28, "SWISS": 25}
OS_LENTA = "SWISS"
ESPECIALIDADES_BI = [
    "Genética Médica",
    "Neurología",
    "Pediatría",
    "Clínica Médica",
    "Cardiología",
    "Nefrología",
]
CENTRO_CON_MAS_REEXTRACCIONES = "Centro de Extracción Córdoba Centro"
# Volumen relativo por Centro (los de CABA y Córdoba concentran más turnos).
CENTROS_PESO = {"Centro de Extracción Palermo": 3, "Centro de Extracción Caballito": 3,
                "Centro de Extracción Córdoba Centro": 2.5}  # fmt: skip
TASA_REEXTRACCION, TASA_REEXTRACCION_CENTRO = 0.05, 0.15  # el triple en un Centro
P_CUPON = 0.24  # sólo aplica si el Paciente paga algo: queda en ~20 % de los Estudios

NOMBRES = [
    "Ana",
    "Bruno",
    "Carla",
    "Diego",
    "Elena",
    "Facundo",
    "Gabriela",
    "Hernán",
    "Inés",
    "Julián",
    "Karina",
    "Lautaro",
    "Micaela",
    "Nicolás",
    "Olga",
    "Pablo",
    "Romina",
    "Santiago",
    "Tamara",
    "Ulises",
    "Valentina",
    "Walter",
    "Ximena",
    "Yamila",
    "Zoe",
    "Agustín",
    "Belén",
    "Camila",
    "Darío",
    "Emilia",
]
APELLIDOS = [
    "Acosta",
    "Benítez",
    "Cabrera",
    "Domínguez",
    "Escobar",
    "Fernández",
    "Giménez",
    "Herrera",
    "Ibáñez",
    "Juárez",
    "Ledesma",
    "Molina",
    "Navarro",
    "Ortiz",
    "Peralta",
    "Quiroga",
    "Ríos",
    "Suárez",
    "Toledo",
    "Vera",
    "Villalba",
    "Zárate",
    "Correa",
    "Medina",
    "Paz",
    "Sosa",
    "Luna",
    "Rojas",
]

TRANSICIONES_POR_TIPO = {(o, d, t) for (o, d), regla in TRANSICIONES.items() for t in regla.tipos}


class Corte(Exception):
    """El recorrido llegó al límite de fechas: el Estudio queda en curso donde está."""


# ---------------------------------------------------------------------------------------------------------
# Identificadores: se reservan desde la secuencia de cada tabla y se ajusta la secuencia al final
# ---------------------------------------------------------------------------------------------------------


class Ids:
    def __init__(self) -> None:
        self._siguiente: dict[str, int] = {}

    async def preparar(self, session: AsyncSession, tablas: list[str]) -> None:
        for t in tablas:
            self._siguiente[t] = int(await session.scalar(text(f"SELECT nextval('{t}_id_seq')")))

    def nuevo(self, tabla: str) -> int:
        valor = self._siguiente[tabla]
        self._siguiente[tabla] += 1
        return valor

    async def ajustar(self, session: AsyncSession) -> None:
        for t in self._siguiente:
            await session.execute(
                text(f"SELECT setval('{t}_id_seq', greatest((SELECT max(id) FROM {t}), 1))")
            )


# ---------------------------------------------------------------------------------------------------------
# Contexto: catálogos ya cargados y filas a insertar
# ---------------------------------------------------------------------------------------------------------


@dataclass
class Ctx:
    rng: random.Random
    ids: Ids
    admin_id: int
    bioinformatico_id: int
    patologias: dict[str, int]
    genes_patologia: dict[int, int]
    obras_sociales: dict[str, int]
    centros: dict[str, int]
    medicos: list[int]
    medicos_cupones: list[int]
    variantes_patogenicas: dict[int, list[int]]
    variantes_vus: dict[int, list[int]]
    filas: dict[type, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    # ux_turno_slot: un Turno RESERVADO o REALIZADO por Centro y horario
    slots: set[tuple[int, datetime]] = field(default_factory=set)

    def reservar_slot(self, centro_id: int, desde: datetime, minimo: datetime) -> datetime:
        """Primer bloque de 15' libre en el Centro desde `desde` (L–V, 9 a 18 hora argentina)."""
        inicio = desde
        while True:
            local = inicio.astimezone(TZ_AR)
            if local.weekday() >= 5 or local.time() >= time(18):
                inicio = datetime.combine(local.date() + timedelta(days=1), time(9), TZ_AR)
                continue
            if local.time() < time(9):
                inicio = datetime.combine(local.date(), time(9), TZ_AR)
                continue
            if inicio > minimo and (centro_id, inicio) not in self.slots:
                self.slots.add((centro_id, inicio))
                return inicio
            inicio += timedelta(minutes=15)

    def agregar(self, modelo: type, **valores: Any) -> dict[str, Any]:
        self.filas[modelo].append(valores)
        return valores


@dataclass
class PacienteBI:
    id: int
    nacimiento: date
    obra_social: str | None
    familia: int | None
    medico_id: int
    estudios: list["EstudioBI"] = field(default_factory=list)


@dataclass
class EstudioBI:
    tmp: int
    paciente: PacienteBI
    tipo: TipoEstudio
    patologia: str
    alta: datetime
    medico_id: int
    urgente: bool
    sospecha: TipoSospecha
    centro: str
    origen: "EstudioBI | None" = None
    # Escenario
    con_cupon: bool = False
    inasistencias_plan: int = 0
    trabado: E | None = None
    reextraccion: bool = False
    rechazo: str | None = None  # None, "queda" o "reautoriza"
    # Resultado de la simulación
    estado: E = E.CREADO
    finalizado_at: datetime | None = None
    inasistencias: int = 0
    tomado_at: datetime | None = None


# ---------------------------------------------------------------------------------------------------------
# Distribuciones (días)
# ---------------------------------------------------------------------------------------------------------


def _lognormal(rng: random.Random, mediana: float, sigma: float, tope: float) -> float:
    return min(rng.lognormvariate(math.log(mediana), sigma), tope)


def _dur_pendiente(rng: random.Random, obra_social: str | None) -> float:
    return _lognormal(rng, 20 if obra_social == OS_LENTA else 7, 0.8, 60)


def _dur_por_pagar(rng: random.Random) -> float:
    return rng.uniform(30, 90) if rng.random() < 0.15 else _lognormal(rng, 6, 0.5, 29)


def _cotizacion(cuando: datetime) -> Decimal:
    """ARS por USD (oficial venta): de ~1050 en enero de 2025 a ~1480 en diciembre de 2026."""
    dias = (cuando.date() - date(2025, 1, 1)).days
    return Decimal(1050 + dias * 430 / 710).quantize(Decimal("0.01"))


# ---------------------------------------------------------------------------------------------------------
# Simulación de un Estudio
# ---------------------------------------------------------------------------------------------------------


class Recorrido:
    """Recorre la máquina de estados con fechas explícitas. `factor` comprime las duraciones."""

    def __init__(self, ctx: Ctx, e: EstudioBI, factor: float) -> None:
        self.ctx, self.e, self.factor = ctx, e, factor
        self.rng = random.Random(f"{SEMILLA}-{e.tmp}")  # mismo recorrido si se repite con otro factor
        self.filas: dict[type, list[dict[str, Any]]] = defaultdict(list)
        self.t = e.alta
        self.estado = E.CREADO
        self.inasistencias = 0
        self.habilitante = E.PAGADO
        self.presupuesto: dict[str, Any] | None = None
        self.pago: dict[str, Any] | None = None
        self.nro_extraccion = 0
        self.finalizado_at: datetime | None = None
        self.tomado_at: datetime | None = None
        self._faltas = 0

    # -- primitivas --------------------------------------------------------------------------------------

    def fila(self, modelo: type, **valores: Any) -> dict[str, Any]:
        self.filas[modelo].append(valores)
        return valores

    def esperar(self, dias: float) -> None:
        nuevo = self.t + timedelta(days=dias * self.factor)
        if nuevo > LIMITE:
            raise Corte
        self.t = nuevo

    def ir(self, destino: E, motivo: str | None = None, usuario: int | None = None) -> None:
        if (self.estado, destino, self.e.tipo) not in TRANSICIONES_POR_TIPO:
            raise AssertionError(f"Transición inválida {self.estado} → {destino} ({self.e.tipo})")
        self.fila(
            EstudioEstadoHistorial,
            estudio_id=self.e.tmp,
            estado_anterior=self.estado,
            estado_nuevo=destino,
            usuario_id=usuario,
            motivo=motivo,
            created_at=self.t,
        )
        self.estado = destino
        if destino == E.FINALIZADO:
            self.finalizado_at = self.t

    # -- recorrido ---------------------------------------------------------------------------------------

    def correr(self) -> None:
        self.fila(
            EstudioEstadoHistorial,
            estudio_id=self.e.tmp,
            estado_anterior=None,
            estado_nuevo=E.CREADO,
            usuario_id=self.e.medico_id,
            motivo="Alta del Estudio",
            created_at=self.t,
        )
        try:
            if self.e.tipo == TipoEstudio.REANALISIS:
                self.esperar(self.rng.uniform(0, 2))
                self.ir(E.EN_ANALISIS_BIOINFORMATICA, "Reanálisis con los datos crudos del Estudio origen")
                self.bioinformatica()
                return
            self.esperar(self.rng.uniform(0, 2))
            self.emitir_presupuesto()
            if self.presupuesto and self.presupuesto["modalidad"] != ModalidadPago.PARTICULAR:
                self.ir(E.PENDIENTE_AUTORIZACION, "Presupuesto con Obra Social", self.ctx.admin_id)
                if not self.autorizacion():
                    return  # rechazado sin reautorización
            else:
                self.ir(E.POR_PAGAR, "Presupuesto particular", self.ctx.admin_id)
            if self.estado == E.POR_PAGAR:
                self.pagar()
            self.extraccion_y_logistica()
            self.bioinformatica()
        except Corte:
            pass

    def emitir_presupuesto(self) -> None:
        e, rng = self.e, self.rng
        obra_social = e.paciente.obra_social
        cobertura = Decimal(rng.choice([50, 60, 70, 80, 90, 100, 100])) if obra_social else Decimal(0)
        cupon_pct = rng.randint(10, 20) if e.con_cupon else None
        genes = rng.choice([1, 1, 1, 2, 3, 5, 6, 8])
        calc = calcular_presupuesto(genes, obra_social is not None, cobertura, cupon_pct)
        cupon_id = self.crear_cupon(cupon_pct) if cupon_pct and calc.descuento_cupon_usd > 0 else None
        self.presupuesto = self.fila(
            Presupuesto,
            id=self.ctx.ids.nuevo("presupuesto"),
            estudio_id=e.tmp,
            cantidad_genes=genes,
            monto_base_usd=calc.monto_base_usd,
            modalidad=calc.modalidad,
            obra_social_id=self.ctx.obras_sociales[obra_social] if obra_social else None,
            cobertura_pct=calc.cobertura_pct,
            cupon_id=cupon_id,
            descuento_cupon_usd=calc.descuento_cupon_usd if cupon_id else Decimal("0.00"),
            monto_a_pagar_usd=calc.monto_a_pagar_usd if cupon_id else calc.monto_paciente_sin_cupon_usd,
            emitido_por=self.ctx.admin_id,
            emitido_at=self.t,
        )
        self.habilitante = E.AUTORIZADO if calc.modalidad == ModalidadPago.OBRA_SOCIAL else E.PAGADO

    def crear_cupon(self, pct: int) -> int:
        ctx, rng = self.ctx, self.rng
        generador = rng.choice(ctx.medicos_cupones) if rng.random() < 0.5 else rng.choice(ctx.medicos)
        creado = self.t - timedelta(days=rng.uniform(10, 90))
        asignado_medico = creado + timedelta(days=rng.uniform(0, 3))
        asignado_paciente = max(asignado_medico, self.t - timedelta(days=rng.uniform(0, 5)))
        cupon_id = ctx.ids.nuevo("cupon")
        self.fila(
            Cupon,
            id=cupon_id,
            codigo=f"BI-{cupon_id:06d}",
            descuento_pct=pct,
            estado=EstadoCupon.USADO,
            generado_por=generador,
            medico_asignado_id=self.e.medico_id,
            paciente_asignado_id=self.e.paciente.id,
            vence_at=creado + timedelta(days=180),
            created_at=creado,
            asignado_medico_at=asignado_medico,
            asignado_paciente_at=asignado_paciente,
            usado_at=self.t,
        )
        return cupon_id

    def autorizacion(self) -> bool:
        """PENDIENTE_AUTORIZACION hasta autorizar; un 12 % se rechaza y la mitad pide reautorización."""
        assert self.presupuesto is not None
        os_id = self.presupuesto["obra_social_id"]
        if self.e.trabado == E.PENDIENTE_AUTORIZACION:
            self.esperar(10_000)  # queda pendiente hasta el corte
        self.esperar(_dur_pendiente(self.rng, self.e.paciente.obra_social))
        reautorizacion: dict[str, Any] | None = None
        if self.e.rechazo:
            rechazo_id = self.ctx.ids.nuevo("autorizacion_obra_social")
            self.fila(
                AutorizacionObraSocial,
                id=rechazo_id,
                estudio_id=self.e.tmp,
                obra_social_id=os_id,
                resultado=ResultadoOS.RECHAZADO,
                motivo="La prestación no está cubierta por el plan del afiliado",
                registrado_por=self.ctx.admin_id,
                created_at=self.t,
            )
            self.ir(E.RECHAZADO, "La prestación no está cubierta por el plan del afiliado", self.ctx.admin_id)
            if self.e.rechazo == "queda":
                return False
            self.esperar(self.rng.uniform(20, 60))
            archivo_id = self.ctx.ids.nuevo("archivo")
            contenido = f"decision-judicial-{self.e.tmp}".encode()
            self.fila(
                Archivo,
                id=archivo_id,
                tipo=TipoArchivo.DECISION_JUDICIAL_PDF,
                nombre="decision-judicial.pdf",
                mime="application/pdf",
                tamano_bytes=len(contenido),
                storage_key=f"seed-bi/decision_judicial_pdf/{archivo_id}",
                sha256=hashlib.sha256(contenido).hexdigest(),
                subido_por=self.ctx.admin_id,
                created_at=self.t,
            )
            reautorizacion = self.fila(
                SolicitudReautorizacion,
                id=self.ctx.ids.nuevo("solicitud_reautorizacion"),
                estudio_id=self.e.tmp,
                rechazo_id=rechazo_id,
                decision_judicial=archivo_id,
                estado=EstadoReaut.PENDIENTE,
                solicitado_por=self.ctx.admin_id,
                created_at=self.t,
                resuelto_at=None,
            )
            self.ir(E.PENDIENTE_AUTORIZACION, "Reautorización con decisión judicial", self.ctx.admin_id)
            self.esperar(_dur_pendiente(self.rng, self.e.paciente.obra_social))
        self.fila(
            AutorizacionObraSocial,
            id=self.ctx.ids.nuevo("autorizacion_obra_social"),
            estudio_id=self.e.tmp,
            obra_social_id=os_id,
            resultado=ResultadoOS.AUTORIZADO,
            motivo=None,
            registrado_por=self.ctx.admin_id,
            created_at=self.t,
        )
        p = self.presupuesto
        self.fila(
            MovimientoFinanciero,
            id=self.ctx.ids.nuevo("movimiento_financiero"),
            estudio_id=self.e.tmp,
            concepto=ConceptoMov.PAGO_OBRA_SOCIAL,
            monto_usd=p["monto_base_usd"] - p["monto_a_pagar_usd"] - p["descuento_cupon_usd"],
            obra_social_id=os_id,
            pago_id=None,
            created_at=self.t,
        )
        if reautorizacion is not None:
            reautorizacion["estado"], reautorizacion["resuelto_at"] = EstadoReaut.AUTORIZADA, self.t
        if p["modalidad"] == ModalidadPago.MIXTA and p["monto_a_pagar_usd"] > 0:
            self.ir(
                E.POR_PAGAR, "Autorizado por la Obra Social. Resta pagar la diferencia", self.ctx.admin_id
            )
        else:
            self.ir(E.AUTORIZADO, "Autorizado por la Obra Social", self.ctx.admin_id)
        return True

    def pagar(self) -> None:
        if self.e.trabado == E.POR_PAGAR:
            self.esperar(10_000)
        self.esperar(_dur_por_pagar(self.rng))
        assert self.presupuesto is not None
        p = self.presupuesto
        mercado_pago = self.rng.random() < 0.40
        pago_id = self.ctx.ids.nuevo("pago")
        sufijo = hashlib.md5(f"{SEMILLA}-{pago_id}".encode()).hexdigest()[:12].upper()
        referencia = f"MP-{sufijo}" if mercado_pago else f"SIM-{sufijo}"
        self.pago = self.fila(
            Pago,
            id=pago_id,
            presupuesto_id=p["id"],
            monto_usd=p["monto_a_pagar_usd"],
            referencia_sim=referencia,
            pagado_por=self.ctx.admin_id,
            created_at=self.t,
            anulado_at=None,
        )
        if mercado_pago:
            cotizacion = _cotizacion(self.t)
            self.fila(
                IntentoMercadoPago,
                referencia=f"bi-{sufijo.lower()}",
                presupuesto_id=p["id"],
                solicitado_por=self.ctx.admin_id,
                monto_usd=p["monto_a_pagar_usd"],
                monto_ars=(p["monto_a_pagar_usd"] * cotizacion).quantize(Decimal("0.01")),
                cotizacion=cotizacion,
                fuente_cotizacion="dolarapi",
                fecha_cotizacion=self.t - timedelta(minutes=5),
                solicitud={"seed": "bi"},
                estado="acreditado",
                orden_id=f"ORD-{sufijo}",
                checkout_url=None,
                pago_id=pago_id,
                creado_at=self.t - timedelta(minutes=5),
            )
        self.fila(
            MovimientoFinanciero,
            id=self.ctx.ids.nuevo("movimiento_financiero"),
            estudio_id=self.e.tmp,
            concepto=ConceptoMov.PAGO_PACIENTE,
            monto_usd=p["monto_a_pagar_usd"],
            obra_social_id=p["obra_social_id"],
            pago_id=pago_id,
            created_at=self.t,
        )
        self.ir(E.PAGADO, f"Pago {referencia}")

    def sacar_turno(self) -> dict[str, Any]:
        self.esperar(self.rng.uniform(1, 10))
        dias = self.rng.uniform(3, 15)
        dia = (self.t + timedelta(days=dias * self.factor)).astimezone(TZ_AR).date()
        deseado = datetime.combine(
            dia, time(self.rng.randint(9, 17), self.rng.choice([0, 15, 30, 45])), TZ_AR
        )
        centro_id = self.ctx.centros[self.e.centro]
        inicio = self.ctx.reservar_slot(centro_id, deseado, self.t)
        turno = self.fila(
            Turno,
            id=self.ctx.ids.nuevo("turno"),
            estudio_id=self.e.tmp,
            centro_id=centro_id,
            inicio=inicio,
            estado=EstadoTurno.RESERVADO,
            created_at=self.t,
            cancelado_at=None,
        )
        self.ir(E.TURNO_SACADO, "Turno reservado")
        if inicio > LIMITE:
            raise Corte
        self.t = max(self.t, inicio)
        return turno

    def extraccion_y_logistica(self) -> None:
        while True:
            turno = self.sacar_turno()
            if self.inasistencias_restantes() > 0:
                self.faltar(turno)
                continue
            turno["estado"] = EstadoTurno.REALIZADO
            self.nro_extraccion += 1
            reextrae = self.e.reextraccion and self.nro_extraccion == 1
            muestra = self.fila(
                Muestra,
                id=self.ctx.ids.nuevo("muestra"),
                estudio_id=self.e.tmp,
                turno_id=turno["id"],
                nro_extraccion=self.nro_extraccion,
                volumen_ml=Decimal(str(round(self.rng.uniform(2.2, 5.0), 2))),
                estado=EstadoMuestra.LISTO_PARA_RETIRAR,
                tomada_at=self.t,
                recolectada_at=None,
                llegada_lab_at=None,
            )
            self.ir(E.LISTO_PARA_RETIRAR, "Muestra tomada en el Centro de Extracción")
            self.esperar(self.rng.uniform(1, 4))
            muestra["recolectada_at"], muestra["estado"] = self.t, EstadoMuestra.EN_CAMINO_LAB_CENTRAL
            self.ir(E.EN_CAMINO_LAB_CENTRAL, "Retirada por el transportista")
            self.esperar(self.rng.uniform(1, 4))
            muestra["llegada_lab_at"], muestra["estado"] = self.t, EstadoMuestra.EN_LAB_CENTRAL
            self.ir(E.EN_LAB_CENTRAL, "Llegó al Laboratorio Central")
            self.esperar(self.rng.uniform(1, 4))
            muestra["estado"] = EstadoMuestra.EN_LOTE
            self.ir(E.EN_ESPERA_RETIRO, "Muestra en Lote")
            self.esperar(self.rng.uniform(1, 20))
            muestra["estado"] = EstadoMuestra.EN_VIAJE_COREA
            self.ir(E.EN_VIAJE_COREA, "Lote retirado por FedEx")
            self.esperar(self.rng.uniform(10, 25))
            if not reextrae:
                muestra["estado"] = EstadoMuestra.PROCESADA
                return
            motivo = self.rng.choice(list(MotivoReextraccion))
            muestra["estado"] = EstadoMuestra(motivo.value)
            if motivo == MotivoReextraccion.VOLUMEN_INSUFICIENTE:
                muestra["volumen_ml"] = Decimal(str(round(self.rng.uniform(1.0, 1.9), 2)))
            self.fila(
                SolicitudReextraccion,
                id=self.ctx.ids.nuevo("solicitud_reextraccion"),
                estudio_id=self.e.tmp,
                muestra_id=muestra["id"],
                motivo=motivo,
                solicitado_por=self.ctx.admin_id,
                created_at=self.t,
            )
            self.ir(self.habilitante, f"Nueva extracción: muestra {motivo.value}", self.ctx.admin_id)

    def inasistencias_restantes(self) -> int:
        return self.e.inasistencias_plan - self._faltas

    def faltar(self, turno: dict[str, Any]) -> None:
        """Turno vencido sin Muestra: AUSENTE. Con la quinta se pierde el pago (perder_pago)."""
        self.t += timedelta(hours=10)  # cierre de jornada
        if self.t > LIMITE:
            raise Corte
        turno["estado"] = EstadoTurno.AUSENTE
        self._faltas += 1
        if self.inasistencias + 1 >= 5:
            assert self.pago is not None and self.presupuesto is not None
            self.pago["anulado_at"] = self.t
            self.fila(
                MovimientoFinanciero,
                id=self.ctx.ids.nuevo("movimiento_financiero"),
                estudio_id=self.e.tmp,
                concepto=ConceptoMov.PERDIDA_POR_INASISTENCIAS,
                monto_usd=self.pago["monto_usd"],
                obra_social_id=self.presupuesto["obra_social_id"],
                pago_id=self.pago["id"],
                created_at=self.t,
            )
            monto = self.pago["monto_usd"]
            self.inasistencias = 0
            self.ir(E.POR_PAGAR, f"5 inasistencias: se perdió el pago de USD {monto}.")
            self.pagar()
            return
        self.inasistencias += 1
        self.ir(self.habilitante, f"Inasistencia {self.inasistencias} de 5. Podés sacar un nuevo Turno.")

    def bioinformatica(self) -> None:
        if self.estado != E.EN_ANALISIS_BIOINFORMATICA:
            self.ir(E.EN_ANALISIS_BIOINFORMATICA, "Datos crudos cargados", self.ctx.admin_id)
        self.esperar(self.rng.uniform(2, 10))
        self.tomado_at = self.t
        self.ir(E.EN_ANALISIS, "Tomado por Bioinformática", self.ctx.bioinformatico_id)
        self.esperar(self.rng.uniform(2, 10))
        self.resultado()
        self.ir(E.FINALIZADO, "Resultado confirmado", self.ctx.bioinformatico_id)

    def resultado(self) -> None:
        rng, ctx = self.rng, self.ctx
        p_positivo = 0.45 if self.e.sospecha == TipoSospecha.FAMILIAR else 0.20
        sorteo = rng.random()
        if sorteo < p_positivo:
            tipo = TipoResultado.POSITIVO
        elif sorteo < p_positivo + 0.03:
            tipo = TipoResultado.NO_CONCLUYENTE
        else:
            tipo = TipoResultado.NEGATIVO
        resultado_id = ctx.ids.nuevo("resultado")
        self.fila(
            Resultado,
            id=resultado_id,
            estudio_id=self.e.tmp,
            tipo=tipo,
            detalle=None,
            pdf_id=None,
            confirmado_por=ctx.bioinformatico_id,
            confirmado_at=self.t,
        )
        patologia_id = ctx.patologias[self.e.patologia]
        if tipo == TipoResultado.POSITIVO:
            self.fila(
                ResultadoVariante,
                resultado_id=resultado_id,
                variante_id=rng.choice(ctx.variantes_patogenicas[patologia_id]),
                clasificacion=ClasifVariante.PATOGENICA,
                hallazgo_secundario=False,
            )
        if rng.random() < 0.15:
            self.fila(
                ResultadoVariante,
                resultado_id=resultado_id,
                variante_id=rng.choice(ctx.variantes_vus[patologia_id]),
                clasificacion=ClasifVariante.SIGNIFICADO_INCIERTO,
                hallazgo_secundario=False,
            )


def simular(ctx: Ctx, e: EstudioBI) -> tuple[Recorrido, bool]:
    """Corre el recorrido. Si un Estudio que debería haber terminado no llega al corte, se comprimen sus
    duraciones para que termine antes (sólo altas de los últimos meses). Devuelve si se comprimió."""
    r = Recorrido(ctx, e, 1.0)
    r.correr()
    debe_terminar = (
        e.trabado is None and (CORTE - e.alta).days >= DIAS_SIEMPRE_EN_CURSO and e.rechazo != "queda"
    )
    if r.estado == E.FINALIZADO or not debe_terminar:
        return r, False
    # Duración natural completa (sin límite) para calcular el factor.
    total = _duracion_sin_limite(ctx, e)
    disponible = (LIMITE - e.alta).total_seconds() / 86400 - 1
    r = Recorrido(ctx, e, max(0.2, disponible / total * 0.95))
    r.correr()
    return r, True


def _duracion_sin_limite(ctx: Ctx, e: EstudioBI) -> float:
    global LIMITE
    original = LIMITE
    LIMITE = datetime(2100, 1, 1, tzinfo=TZ_AR)
    try:
        r = Recorrido(ctx, e, 1.0)
        r.correr()
    finally:
        LIMITE = original
    assert r.finalizado_at is not None
    return (r.finalizado_at - e.alta).total_seconds() / 86400


# ---------------------------------------------------------------------------------------------------------
# Catálogos, médicos, pacientes y plan de Estudios
# ---------------------------------------------------------------------------------------------------------


async def _asegurar_catalogos(session: AsyncSession) -> None:
    existentes = set(await session.scalars(select(ObraSocial.codigo_externo)))
    for nombre, codigo in OBRAS_SOCIALES_EXTRA:
        if codigo not in existentes:
            session.add(ObraSocial(nombre=nombre, codigo_externo=codigo))
    especialidades = {n.lower() for n in await session.scalars(select(Especialidad.nombre))}
    for nombre in ESPECIALIDADES_BI:
        if nombre.lower() not in especialidades:
            session.add(Especialidad(nombre=nombre))
    await session.flush()


async def _crear_medicos(session: AsyncSession, rng: random.Random) -> list[int]:
    especialidades = {
        n.lower(): i for i, n in (await session.execute(select(Especialidad.id, Especialidad.nombre)))
    }
    password_hash = security.hashear_password(PASSWORD_DEMO)
    ids: list[int] = []
    for i in range(1, 15):
        u = Usuario(
            email=f"medico{i:02d}@{MARCA}",
            password_hash=password_hash,
            rol=RolUsuario.MEDICO_TRATANTE,
            nombre=rng.choice(NOMBRES),
            apellido=rng.choice(APELLIDOS),
            telefono=f"+54 11 4{rng.randint(100, 999)}-{rng.randint(1000, 9999)}",
        )
        session.add(u)
        await session.flush()
        session.add(ProfesionalMedico(usuario_id=u.id, matricula=f"MN {200000 + i}"))
        await session.flush()
        principal = ESPECIALIDADES_BI[(i - 1) % len(ESPECIALIDADES_BI)]
        session.add(
            ProfesionalEspecialidad(usuario_id=u.id, especialidad_id=especialidades[principal.lower()])
        )
        ids.append(u.id)
    await session.flush()
    return ids


async def _crear_variantes(session: AsyncSession, genes: dict[int, int]) -> tuple[dict[int, list[int]], ...]:
    patogenicas: dict[int, list[int]] = defaultdict(list)
    vus: dict[int, list[int]] = defaultdict(list)
    n = 0
    for patologia_id, gen_id in genes.items():
        for destino, prefijo in ((patogenicas, "c.1"), (vus, "c.2")):
            for k in range(3):
                n += 1
                v = Variante(gen_id=gen_id, nomenclatura=f"{prefijo}{k}{n:02d}A>G", id_externo=f"SEED-BI-{n}")
                session.add(v)
                await session.flush()
                destino[patologia_id].append(v.id)
    return patogenicas, vus


def _fechas_de_alta(rng: random.Random, n: int) -> list[datetime]:
    """Tendencia creciente (2026 ≈ 30 % más que 2025) y enero/febrero al 60 %."""
    meses = [(a, m) for a in (2025, 2026) for m in range(1, 13)]
    pesos = []
    for i, (a, m) in enumerate(meses):
        w = 1 + 0.029 * i
        if m in (1, 2):
            w *= 0.6
        if (a, m) == (2026, 12):
            w *= ULTIMA_ALTA.day / 31
        if (a, m) == (2025, 1):
            w *= 30 / 31
        pesos.append(w)
    altas: list[datetime] = []
    for a, m in rng.choices(meses, weights=pesos, k=n):
        primero = PRIMER_ALTA.day if (a, m) == (2025, 1) else 1
        ultimo = (
            ULTIMA_ALTA.day
            if (a, m) == (2026, 12)
            else (date(a + m // 12, m % 12 + 1, 1) - timedelta(days=1)).day
        )
        dia = date(a, m, rng.randint(primero, ultimo))
        while dia.weekday() >= 5:
            dia -= timedelta(days=1)
        if dia < PRIMER_ALTA:
            dia = PRIMER_ALTA
        altas.append(datetime.combine(dia, time(rng.randint(9, 17), rng.randint(0, 59)), TZ_AR))
    return sorted(altas)


def _nacimiento(rng: random.Random) -> date:
    edad = min(
        85,
        max(
            0,
            int(
                rng.choice(
                    [rng.uniform(0, 17), rng.uniform(18, 64), rng.uniform(18, 64), rng.uniform(65, 85)]
                )
            ),
        ),
    )
    return date(2025, 6, 1) - timedelta(days=int(edad * 365.25 + rng.randint(0, 364)))


# ---------------------------------------------------------------------------------------------------------
# Borrado de una corrida anterior
# ---------------------------------------------------------------------------------------------------------

BORRAR = [
    "CREATE TEMP TABLE bi_estudio ON COMMIT DROP AS SELECT e.id FROM estudio e"
    f" JOIN paciente p ON p.id = e.paciente_id WHERE p.email_contacto LIKE '%@{MARCA}'",
    "CREATE TEMP TABLE bi_presupuesto ON COMMIT DROP AS"
    " SELECT id FROM presupuesto WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM movimiento_financiero WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM intento_mercadopago WHERE presupuesto_id IN (SELECT id FROM bi_presupuesto)",
    "DELETE FROM pago WHERE presupuesto_id IN (SELECT id FROM bi_presupuesto)",
    "DELETE FROM presupuesto WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM solicitud_reautorizacion WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM autorizacion_obra_social WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM solicitud_reextraccion WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM resultado WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM muestra_estado_historial WHERE muestra_id IN"
    " (SELECT id FROM muestra WHERE estudio_id IN (SELECT id FROM bi_estudio))",
    "DELETE FROM datos_crudos WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM muestra WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM notificacion WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM turno WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM integracion_log WHERE estudio_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM reevaluacion_vus WHERE estudio_reevaluacion_id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM estudio WHERE id IN (SELECT id FROM bi_estudio)",
    "DELETE FROM cupon WHERE codigo LIKE 'BI-%'",
    f"DELETE FROM paciente WHERE email_contacto LIKE '%@{MARCA}'",
    "DELETE FROM archivo WHERE storage_key LIKE 'seed-bi/%'",
    "DELETE FROM variante WHERE id_externo LIKE 'SEED-BI-%'",
    f"DELETE FROM usuario WHERE email LIKE '%@{MARCA}'",
]  # fmt: skip


SECUENCIAS = [
    "paciente", "estudio", "presupuesto", "pago", "turno", "muestra", "autorizacion_obra_social", "archivo",
    "cupon", "resultado", "movimiento_financiero", "solicitud_reautorizacion", "solicitud_reextraccion",
    "familiar", "diagnostico_presuntivo", "estudio_estado_historial", "usuario", "variante",
]  # fmt: skip


async def _reiniciar_secuencias(session: AsyncSession) -> None:
    """Después del borrado, cada secuencia sigue desde el máximo que quedó: los ids y los códigos EST- salen
    iguales en cada corrida."""
    for t in SECUENCIAS:
        await session.execute(
            text(f"SELECT setval('{t}_id_seq', coalesce((SELECT max(id) FROM {t}), 0) + 1, false)")
        )
    await session.execute(
        text(
            "SELECT setval('familia_seq',"
            " coalesce((SELECT max(substr(familia_codigo, 5)::int) FROM paciente), 0) + 1, false)"
        )
    )


# ---------------------------------------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------------------------------------

ORDEN_INSERCION = [
    Archivo, Cupon, Presupuesto, Pago, IntentoMercadoPago, MovimientoFinanciero, AutorizacionObraSocial,
    SolicitudReautorizacion, Turno, Muestra, SolicitudReextraccion, Resultado, ResultadoVariante,
    EstudioEstadoHistorial,
]  # fmt: skip


async def cargar(session: AsyncSession) -> dict[str, Any]:
    rng = random.Random(SEMILLA)
    for sql in BORRAR:
        await session.execute(text(sql))
    await _reiniciar_secuencias(session)
    await _asegurar_catalogos(session)

    admin_id = await session.scalar(select(Usuario.id).where(Usuario.rol == RolUsuario.ADMINISTRATIVO))
    bioinf_id = await session.scalar(select(Usuario.id).where(Usuario.rol == RolUsuario.BIOINFORMATICO))
    medico_base = list(
        await session.scalars(select(Usuario.id).where(Usuario.rol == RolUsuario.MEDICO_TRATANTE))
    )
    if admin_id is None or bioinf_id is None or not medico_base:
        raise SystemExit(
            "Falta el seed de catálogos: corré antes `python -m app.seed grabacion` en lisogen_bi."
        )
    patologias = {n: i for i, n in await session.execute(select(Patologia.id, Patologia.nombre))}
    genes = {
        pid: gid
        for pid, gid in await session.execute(
            select(PatologiaGen.patologia_id, PatologiaGen.gen_id).order_by(PatologiaGen.gen_id.desc())
        )
    }
    obras = {c: i for i, c in await session.execute(select(ObraSocial.id, ObraSocial.codigo_externo))}
    centros = {n: i for i, n in await session.execute(select(CentroExtraccion.id, CentroExtraccion.nombre))}
    medicos = medico_base + await _crear_medicos(session, rng)
    patogenicas, vus = await _crear_variantes(session, genes)
    ids = Ids()
    await ids.preparar(
        session,
        ["paciente", "estudio", "presupuesto", "pago", "turno", "muestra", "autorizacion_obra_social",
         "archivo", "cupon", "resultado", "movimiento_financiero", "solicitud_reautorizacion",
         "solicitud_reextraccion", "familiar", "diagnostico_presuntivo"],
    )  # fmt: skip
    ctx = Ctx(
        rng=rng,
        ids=ids,
        admin_id=admin_id,
        bioinformatico_id=bioinf_id,
        patologias=patologias,
        genes_patologia=genes,
        obras_sociales=obras,
        centros=centros,
        medicos=medicos,
        medicos_cupones=rng.sample(medicos, 3),
        variantes_patogenicas=patogenicas,
        variantes_vus=vus,
    )

    # -- Pacientes y familias --------------------------------------------------------------------------
    pesos_medico = [rng.uniform(0.5, 3) for _ in medicos]
    pacientes = [
        PacienteBI(
            id=ids.nuevo("paciente"),
            nacimiento=_nacimiento(rng),
            obra_social=rng.choices(list(OS_PESO), weights=list(OS_PESO.values()))[0]
            if rng.random() < 0.7
            else None,
            familia=None,
            medico_id=rng.choices(medicos, weights=pesos_medico)[0],
        )
        for _ in range(N_PACIENTES)
    ]
    en_familia = rng.sample(pacientes, N_FAMILIAS * 3)
    for i, p in enumerate(en_familia):
        p.familia = i % N_FAMILIAS

    # -- Plan de Estudios --------------------------------------------------------------------------------
    centros_peso = {n: CENTROS_PESO.get(n, 1) for n in centros}
    altas = _fechas_de_alta(rng, N_EXOMAS)
    asignados = pacientes + [rng.choice(pacientes) for _ in range(N_EXOMAS - N_PACIENTES)]
    rng.shuffle(asignados)
    estudios: list[EstudioBI] = []
    for tmp, (alta, paciente) in enumerate(zip(altas, asignados, strict=True)):
        usadas = {x.patologia for x in paciente.estudios}
        opciones = [n for n in PATOLOGIAS_PESO if n not in usadas] or list(PATOLOGIAS_PESO)
        patologia = rng.choices(opciones, weights=[PATOLOGIAS_PESO[n] for n in opciones])[0]
        familiar = paciente.familia is not None and rng.random() < 0.95
        e = EstudioBI(
            tmp=tmp,
            paciente=paciente,
            tipo=TipoEstudio.EXOMA,
            patologia=patologia,
            alta=alta,
            medico_id=paciente.medico_id,
            urgente=rng.random() < (0.28 if patologia == "Pompe" else 0.03),
            sospecha=TipoSospecha.FAMILIAR if familiar else TipoSospecha.CLINICA,
            centro=rng.choices(list(centros_peso), weights=list(centros_peso.values()))[0],
            con_cupon=rng.random() < P_CUPON,
            reextraccion=False,
        )
        tasa = TASA_REEXTRACCION_CENTRO if e.centro == CENTRO_CON_MAS_REEXTRACCIONES else TASA_REEXTRACCION
        e.reextraccion = rng.random() < tasa
        if paciente.obra_social and rng.random() < 0.12:
            e.rechazo = rng.choice(["queda", "reautoriza"])
        if rng.random() < 0.10:
            e.inasistencias_plan = rng.choice([1, 2])
        paciente.estudios.append(e)
        estudios.append(e)

    # Trabados a propósito y los 3 con 5 inasistencias (pagan: particular o mixta).
    candidatos = [e for e in estudios if 50 <= (CORTE - e.alta).days <= 80 and e.rechazo is None]
    rng.shuffle(candidatos)
    # 2 de los trabados en POR_PAGAR tienen el Presupuesto emitido hace 95–110 días (deuda de más de 90 días):
    # el alta es 1–2 días antes de la emisión, y el historial queda en POR_PAGAR desde ahí hasta el corte.
    viejos = [
        e
        for e in estudios
        if 96 <= (CORTE - e.alta).days <= 111 and e.rechazo is None and e.paciente.obra_social is None
    ]
    rng.shuffle(viejos)
    assert len(viejos) >= 2, "no hay altas particulares de hace 96–111 días para la deuda de más de 90 días"
    por_pagar = [e for e in candidatos if e.paciente.obra_social is None][
        : N_TRABADOS_POR_PAGAR - 2
    ] + viejos[:2]
    pendientes = [e for e in candidatos if e.paciente.obra_social is not None][:N_TRABADOS_PENDIENTE]
    for e in por_pagar:
        e.trabado = E.POR_PAGAR
    for e in pendientes:
        e.trabado = E.PENDIENTE_AUTORIZACION
    cinco = [
        e for e in estudios
        if e.paciente.obra_social is None and e.trabado is None and (CORTE - e.alta).days > 250
    ]  # fmt: skip
    for e in rng.sample(cinco, N_CINCO_INASISTENCIAS):
        e.inasistencias_plan = 5

    # -- Simulación de los Exomas ------------------------------------------------------------------------
    recorridos: dict[int, Recorrido] = {}
    comprimidos = 0
    for e in estudios:
        r, comprimido = simular(ctx, e)
        comprimidos += comprimido
        recorridos[e.tmp] = r

    # -- Reanálisis: sobre Exomas finalizados con tiempo para reanalizar ---------------------------------
    hasta_origen = datetime(2026, 10, 1, tzinfo=TZ_AR)
    finalizados = [
        e for e in estudios if (fin := recorridos[e.tmp].finalizado_at) is not None and fin < hasta_origen
    ]
    for origen in rng.sample(finalizados, N_REANALISIS):
        fin_origen = recorridos[origen.tmp].finalizado_at
        assert fin_origen is not None
        desde = fin_origen + timedelta(days=30)
        hasta = datetime.combine(ULTIMA_ALTA, time(17), TZ_AR) - timedelta(days=40)
        alta = desde + (hasta - desde) * rng.random() if hasta > desde else desde
        e = EstudioBI(
            tmp=len(estudios),
            paciente=origen.paciente,
            tipo=TipoEstudio.REANALISIS,
            patologia=origen.patologia,
            alta=alta,
            medico_id=origen.medico_id,
            urgente=False,
            sospecha=origen.sospecha,
            centro=origen.centro,
            origen=origen,
        )
        origen.paciente.estudios.append(e)
        estudios.append(e)
        r, comprimido = simular(ctx, e)
        comprimidos += comprimido
        recorridos[e.tmp] = r

    # -- Ids definitivos por orden de alta (EST-AAAA-NNNNNN) ---------------------------------------------
    id_de: dict[int, int] = {}
    for e in sorted(estudios, key=lambda x: (x.alta, x.tmp)):
        id_de[e.tmp] = ids.nuevo("estudio")

    # -- Filas -------------------------------------------------------------------------------------------
    filas: dict[type, list[dict[str, Any]]] = defaultdict(list)
    familia_codigo: dict[int, str] = {}
    for p in pacientes:
        if p.familia is not None and p.familia not in familia_codigo:
            familia_codigo[p.familia] = str(
                await session.scalar(text("SELECT 'FAM-' || lpad(nextval('familia_seq')::text, 6, '0')"))
            )
    for p in pacientes:
        primer_alta = min(e.alta for e in p.estudios)
        creado = primer_alta - timedelta(days=rng.uniform(0, 20))
        edad = (primer_alta.date() - p.nacimiento).days // 365
        codigo_familia = familia_codigo.get(p.familia) if p.familia is not None else None
        if codigo_familia is None:
            codigo_familia = str(
                await session.scalar(text("SELECT 'FAM-' || lpad(nextval('familia_seq')::text, 6, '0')"))
            )
        filas[Paciente].append(
            {
                "id": p.id,
                "usuario_id": None,
                "dni": str(90_000_000 + p.id),
                "nombre": rng.choice(NOMBRES),
                "apellido": rng.choice(APELLIDOS),
                "fecha_nacimiento": p.nacimiento,
                "telefono": f"+54 11 5{rng.randint(100, 999)}-{rng.randint(1000, 9999)}",
                "email_contacto": f"pac{p.id:05d}@{MARCA}",
                "es_menor_al_alta": edad < 18,
                "obra_social_id": obras[p.obra_social] if p.obra_social else None,
                "nro_afiliado": f"{rng.randint(10**9, 10**10 - 1)}" if p.obra_social else None,
                "resumen_historia_clinica": "Paciente generado para el tablero de BI.",
                "familiograma_archivo_id": None,
                "familia_codigo": codigo_familia,
                "familiograma_advertencias": [],
                "medico_alta_id": p.medico_id,
                "created_at": creado,
            }
        )
        if p.familia is not None:
            for parentesco in rng.sample(list(Parentesco)[:-1], rng.randint(2, 4)):
                filas[Familiar].append(
                    {
                        "id": ids.nuevo("familiar"),
                        "paciente_id": p.id,
                        "parentesco": parentesco,
                        "nombre": rng.choice(NOMBRES),
                        "apellido": rng.choice(APELLIDOS),
                        "lado": None,
                        "sintomas": None,
                        "patologia_diagnosticada": None,
                    }
                )
        vistas: set[str] = set()
        for e in sorted(p.estudios, key=lambda x: x.alta):
            if e.patologia in vistas:
                continue
            vistas.add(e.patologia)
            filas[DiagnosticoPresuntivo].append(
                {
                    "id": ids.nuevo("diagnostico_presuntivo"),
                    "paciente_id": p.id,
                    "patologia_id": patologias[e.patologia],
                    "tipo_sospecha": e.sospecha,
                    "medico_id": e.medico_id,
                    "created_at": min(creado + timedelta(hours=1), e.alta),
                }
            )

    for e in estudios:
        r = recorridos[e.tmp]
        nuevo = id_de[e.tmp]
        filas[Estudio].append(
            {
                "id": nuevo,
                "codigo": f"EST-{e.alta.year}-{nuevo:06d}",
                "paciente_id": e.paciente.id,
                "medico_tratante_id": e.medico_id,
                "tipo": e.tipo,
                "estudio_origen_id": id_de[e.origen.tmp] if e.origen else None,
                "estado": r.estado,
                "evalua_hallazgos_secundarios": False,
                "urgente": e.urgente,
                "inasistencias": r.inasistencias,
                "bioinformatico_id": bioinf_id if r.tomado_at else None,
                "tomado_at": r.tomado_at,
                "version": 1,
                "created_at": e.alta,
                "finalizado_at": r.finalizado_at,
            }
        )
        filas[EstudioPatologia].append({"estudio_id": nuevo, "patologia_id": patologias[e.patologia]})
        for modelo, lista in r.filas.items():
            for f in lista:
                if "estudio_id" in f:
                    f["estudio_id"] = id_de[f["estudio_id"]]
                filas[modelo].append(f)

    for modelo in [Paciente, Familiar, DiagnosticoPresuntivo, Estudio, EstudioPatologia, *ORDEN_INSERCION]:
        lista = filas.get(modelo, [])
        for i in range(0, len(lista), 1000):
            await session.execute(insert(modelo), lista[i : i + 1000])
    # historial: sin id explícito, lo pone la secuencia
    await ids.ajustar(session)

    estados = Counter(f["estado"] for f in filas[Estudio])
    return {
        "estudios": len(filas[Estudio]),
        "pacientes": len(filas[Paciente]),
        "comprimidos": comprimidos,
        "estados": estados,
        "filas": {getattr(m, "__tablename__", m.__name__): len(v) for m, v in filas.items()},
    }


async def main() -> None:
    url = get_settings().database_url
    if not url.rstrip("/").endswith("/lisogen_bi"):
        sys.exit("El seed de BI sólo corre contra la base lisogen_bi (DATABASE_URL=.../lisogen_bi).")
    async with get_sessionmaker()() as session, session.begin():
        resumen = await cargar(session)
    await get_engine().dispose()
    print(f"Seed BI cargado en lisogen_bi: {resumen['estudios']} Estudios, {resumen['pacientes']} Pacientes.")
    print(f"Estudios con duraciones comprimidas para cerrar antes del corte: {resumen['comprimidos']}")
    print("Estados:", ", ".join(f"{k}={v}" for k, v in sorted(resumen["estados"].items())))
    print("Filas:", ", ".join(f"{k}={v}" for k, v in sorted(resumen["filas"].items())))


if __name__ == "__main__":
    asyncio.run(main())
