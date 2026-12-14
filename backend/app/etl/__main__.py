"""`python -m app.etl [--corte AAAA-MM-DD]`: recarga completa del DW (truncate + load) en una transacción."""

import argparse
import asyncio
import re
import time
from datetime import date
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.etl import dim_fecha, estaticas
from app.etl.db import get_dw_engine

DDL = Path(__file__).with_name("ddl.sql")

TABLAS = [
    "fact_movimiento_financiero",
    "fact_paso_estado",
    "fact_estudio",
    "dim_fecha",
    "dim_estado",
    "dim_paciente",
    "dim_medico",
    "dim_patologia",
    "dim_obra_social",
    "dim_centro_extraccion",
    "dim_perfil_estudio",
    "dim_tipo_movimiento",
    "dim_tramo_deuda",
]

CONTEOS = ["dim_fecha", "dim_estado", "dim_tramo_deuda", "dim_tipo_movimiento"]


def sentencias_ddl() -> list[str]:
    sin_comentarios = re.sub(r"--[^\n]*", "", DDL.read_text(encoding="utf-8"))
    return [s.strip() for s in sin_comentarios.split(";") if s.strip()]


async def crear_esquema_si_falta(conn: AsyncConnection) -> None:
    existe = await conn.scalar(text("SELECT to_regclass('public.dim_fecha')"))
    if existe is None:
        for sentencia in sentencias_ddl():
            await conn.exec_driver_sql(sentencia)


async def main(corte: date) -> None:
    inicio = time.perf_counter()
    engine = get_dw_engine()
    try:
        async with engine.begin() as conn:
            await crear_esquema_si_falta(conn)
            await conn.exec_driver_sql(f"TRUNCATE {', '.join(TABLAS)} RESTART IDENTITY")
            await dim_fecha.cargar(conn)
            await estaticas.cargar(conn)
            for tabla in CONTEOS:
                n = await conn.scalar(text(f"SELECT count(*) FROM {tabla}"))  # noqa: S608 (nombres fijos de CONTEOS)
                print(f"{tabla:<22}{n:>6}")
    finally:
        await engine.dispose()
    print(f"ETL OK en {time.perf_counter() - inicio:.2f} s")


def _parsear() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.etl", description="Recarga el DW lisogen_dw.")
    parser.add_argument(
        "--corte",
        type=date.fromisoformat,
        default=date.today(),
        help="fecha de corte AAAA-MM-DD (por defecto, hoy); se usa a partir de la carga de hechos",
    )
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(_parsear().corte))
