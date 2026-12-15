"""Dimensiones estáticas: DimEstado, DimTramoDeuda y DimTipoMovimiento."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain.enums import EstadoEstudio

# Los códigos coinciden con app.domain.enums.EstadoEstudio (salvo SIN_DATO, la fila 0).
# `orden` sigue el flujo de app.domain.estados.TRANSICIONES; las estado_key no cambian entre corridas.
ESTADOS = [
    (0, "SIN_DATO", "Sin dato", "Sin dato", "Sin dato", False, 0),
    (1, "CREADO", "Creado", "Administrativa", "Laboratorio", False, 1),
    (2, "PENDIENTE_AUTORIZACION", "Pendiente de autorización", "Administrativa", "Obra Social", True, 2),
    (3, "RECHAZADO", "Rechazado", "Administrativa", "Paciente", True, 3),
    (15, "AUTORIZADO", "Autorizado", "Pago y turno", "Paciente", True, 4),
    (4, "POR_PAGAR", "Por pagar", "Pago y turno", "Paciente", True, 5),
    (5, "PAGADO", "Pagado", "Pago y turno", "Paciente", True, 6),
    (6, "TURNO_SACADO", "Turno sacado", "Pago y turno", "Paciente", True, 7),
    (7, "LISTO_PARA_RETIRAR", "Listo para retirar", "Logística", "Logística", False, 8),
    (8, "EN_CAMINO_LAB_CENTRAL", "En camino al lab central", "Logística", "Logística", False, 9),
    (9, "EN_LAB_CENTRAL", "En lab central", "Logística", "Laboratorio", False, 10),
    (10, "EN_ESPERA_RETIRO", "En espera de retiro", "Logística", "Laboratorio", False, 11),
    (11, "EN_VIAJE_COREA", "En viaje a Corea", "Secuenciación", "Corea y FedEx", True, 12),
    (
        12,
        "EN_ANALISIS_BIOINFORMATICA",
        "En cola de bioinformática",
        "Bioinformática",
        "Bioinformática",
        False,
        13,
    ),
    (13, "EN_ANALISIS", "En análisis", "Bioinformática", "Bioinformática", False, 14),
    (14, "FINALIZADO", "Finalizado", "Cerrado", "—", False, 15),
]

ESTADO_KEY: dict[str, int] = {codigo: key for key, codigo, *_ in ESTADOS}
ESTADO_EXTERNO: dict[int, bool] = {fila[0]: fila[5] for fila in ESTADOS}

_faltantes = {e.value for e in EstadoEstudio} - ESTADO_KEY.keys()
if _faltantes:
    raise RuntimeError(f"dim_estado no tiene fila para: {sorted(_faltantes)}")

TRAMOS_DEUDA = [
    (0, "Sin deuda", None, None, 0),
    (1, "0–30 días", 0, 30, 1),
    (2, "31–60 días", 31, 60, 2),
    (3, "61–90 días", 61, 90, 3),
    (4, "Más de 90 días", 91, None, 4),
]

TIPOS_MOVIMIENTO = [
    (0, "Sin dato", "Sin dato", "Sin dato"),
    (1, "Ingreso", "Pago paciente", "Mercado Pago"),
    (2, "Ingreso", "Pago paciente", "Simulado"),
    (3, "Ingreso", "Cobertura OS", "Obra social"),
    (4, "Descuento", "Descuento cupón", "Cupón"),
    (5, "Pérdida", "Pérdida por inasistencias", "Inasistencias"),
]


def _filas(columnas: tuple[str, ...], valores: list[tuple]) -> list[dict]:
    return [dict(zip(columnas, v, strict=True)) for v in valores]


async def cargar(conn: AsyncConnection) -> None:
    col_estado = ("estado_key", "codigo", "estado", "etapa", "responsable", "es_externo", "orden")
    await conn.execute(
        text(
            "INSERT INTO dim_estado (estado_key, codigo, estado, etapa, responsable, es_externo, orden) "
            "VALUES (:estado_key, :codigo, :estado, :etapa, :responsable, :es_externo, :orden)"
        ),
        _filas(col_estado, ESTADOS),
    )
    col_tramo = ("tramo_key", "tramo", "dias_desde", "dias_hasta", "orden")
    await conn.execute(
        text(
            "INSERT INTO dim_tramo_deuda (tramo_key, tramo, dias_desde, dias_hasta, orden) "
            "VALUES (:tramo_key, :tramo, :dias_desde, :dias_hasta, :orden)"
        ),
        _filas(col_tramo, TRAMOS_DEUDA),
    )
    col_mov = ("tipo_mov_key", "naturaleza", "tipo", "medio")
    await conn.execute(
        text(
            "INSERT INTO dim_tipo_movimiento (tipo_mov_key, naturaleza, tipo, medio) "
            "VALUES (:tipo_mov_key, :naturaleza, :tipo, :medio)"
        ),
        _filas(col_mov, TIPOS_MOVIMIENTO),
    )
