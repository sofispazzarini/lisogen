"""FactMovimientoFinanciero: los movimientos de la fuente más el descuento por Cupón, que se genera.

movimiento_financiero tiene estudio_id y pago_id directos. Un PAGO_PACIENTE es de Mercado Pago si su pago
tiene un intento_mercadopago con ese pago_id (UNIQUE); si no, es un pago simulado."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain.enums import ConceptoMov
from app.etl.dimensiones import Mapas
from app.etl.estudio_base import ClavesEstudio
from app.etl.fact_paso_estado import fecha_key
from app.etl.fuente import Fuente

MERCADO_PAGO, SIMULADO, COBERTURA_OS, CUPON, PERDIDA = 1, 2, 3, 4, 5

INSERT = text(
    """
    INSERT INTO fact_movimiento_financiero (
      codigo_estudio, id_transaccion, fecha_key, tipo_mov_key, paciente_key, medico_key, patologia_key,
      obra_social_key, monto_usd
    ) VALUES (
      :codigo_estudio, :id_transaccion, :fecha_key, :tipo_mov_key, :paciente_key, :medico_key,
      :patologia_key, :obra_social_key, :monto_usd
    )
    """
)


def armar_filas(
    fuente: Fuente, claves: dict[int, ClavesEstudio], mapas: Mapas
) -> tuple[list[dict[str, Any]], list[int]]:
    """Devuelve las filas y los ids de PAGO_PACIENTE que no se pudieron ligar a un pago."""
    pagos = {p["id"]: p for p in fuente.pagos}
    filas: list[dict[str, Any]] = []
    sin_pago: list[int] = []

    def fila(c: ClavesEstudio, id_tx: str | None, cuando: Any, tipo: int, monto: Any, medico: int) -> None:
        filas.append(
            {
                "codigo_estudio": c.codigo,
                "id_transaccion": id_tx,
                "fecha_key": fecha_key(cuando),
                "tipo_mov_key": tipo,
                "paciente_key": c.paciente_key,
                "medico_key": medico,
                "patologia_key": c.patologia_key,
                "obra_social_key": c.obra_social_key,
                "monto_usd": monto,
            }
        )

    for m in fuente.movimientos:
        c = claves[m["estudio_id"]]
        if m["concepto"] == ConceptoMov.PAGO_PACIENTE:
            pago = pagos.get(m["pago_id"])
            if pago is None:
                sin_pago.append(m["id"])
                fila(c, None, m["created_at"], SIMULADO, m["monto_usd"], c.medico_key)
            elif pago["mp_referencia"] is not None:
                id_tx = pago["mp_orden_id"] or pago["referencia_sim"]
                fila(c, id_tx, m["created_at"], MERCADO_PAGO, m["monto_usd"], c.medico_key)
            else:
                fila(c, pago["referencia_sim"], m["created_at"], SIMULADO, m["monto_usd"], c.medico_key)
        elif m["concepto"] == ConceptoMov.PAGO_OBRA_SOCIAL:
            fila(c, f"OS-{m['id']}", m["created_at"], COBERTURA_OS, m["monto_usd"], c.medico_key)
        elif m["concepto"] == ConceptoMov.PERDIDA_POR_INASISTENCIAS:
            fila(c, f"PER-{m['id']}", m["created_at"], PERDIDA, m["monto_usd"], c.medico_key)
        else:
            raise RuntimeError(f"Concepto de movimiento sin tipo en el DW: {m['concepto']}")

    # El descuento por Cupón no es un movimiento en la fuente: se genera desde el Presupuesto.
    cupones = {cu["estudio_id"]: cu for cu in fuente.cupones_usados}
    for e in fuente.estudios:
        if e["presupuesto_id"] is None or not e["descuento_cupon_usd"] or e["descuento_cupon_usd"] <= 0:
            continue
        c = claves[e["id"]]
        cu = cupones.get(e["id"])
        cuando = (cu["usado_at"] if cu else None) or e["emitido_at"]
        medico = mapas.medico.get(cu["generado_por"], 0) if cu else 0
        id_tx = f"CUP-{cu['cupon_id']}" if cu else None
        fila(c, id_tx, cuando, CUPON, e["descuento_cupon_usd"], medico)
    return filas, sin_pago


async def cargar(
    conn: AsyncConnection, fuente: Fuente, claves: dict[int, ClavesEstudio], mapas: Mapas
) -> list[int]:
    filas, sin_pago = armar_filas(fuente, claves, mapas)
    if filas:
        await conn.execute(INSERT, filas)
    return sin_pago
