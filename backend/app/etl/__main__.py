"""`python -m app.etl [--corte AAAA-MM-DD]`: recrea el DW y lo recarga completo en una transacción."""

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import date, datetime
from datetime import time as hora
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain.reglas import TZ_AR
from app.etl import dim_fecha, dimensiones, estaticas, fact_estudio, fact_movimiento, fact_paso_estado, fuente
from app.etl.db import get_dw_engine
from app.etl.dimensiones import OBRA_SOCIAL_PARTICULAR_KEY
from app.etl.estudio_base import ClavesEstudio, claves_por_estudio
from app.etl.validaciones import ValidacionError, validar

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


# El ETL recrea las tablas y se pierden los permisos: se vuelven a dar en la misma transacción, si el rol
# de lectura ya existe (lo crea una sola vez `python -m app.etl.lector`).
PERMISOS_LECTOR = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_reader') THEN
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO bi_reader;
  END IF;
END
$$
"""


async def registrar_corrida(
    conn: AsyncConnection, corte: datetime, validaciones: list[dict[str, object]], duracion_s: float
) -> None:
    filas = {}
    for tabla in TABLAS:
        filas[tabla] = await conn.scalar(text(f"SELECT count(*) FROM {tabla}"))  # noqa: S608 (TABLAS fijas)
    await conn.execute(
        text(
            "INSERT INTO etl_corrida (corte, filas, validaciones, duracion_s) "
            "VALUES (:corte, CAST(:filas AS jsonb), CAST(:validaciones AS jsonb), :duracion)"
        ),
        {
            "corte": corte,
            "filas": json.dumps(filas),
            "validaciones": json.dumps(validaciones, ensure_ascii=False),
            "duracion": round(duracion_s, 2),
        },
    )


def sentencias_ddl() -> list[str]:
    sin_comentarios = re.sub(r"--[^\n]*", "", DDL.read_text(encoding="utf-8"))
    return [s.strip() for s in sin_comentarios.split(";") if s.strip()]


async def recrear_esquema(conn: AsyncConnection) -> None:
    await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {', '.join(TABLAS)} CASCADE")
    for sentencia in sentencias_ddl():
        await conn.exec_driver_sql(sentencia)


async def imprimir_resumen(conn: AsyncConnection, claves: dict[int, ClavesEstudio]) -> None:
    print("Filas por tabla:")
    for tabla in sorted(TABLAS):
        n = await conn.scalar(text(f"SELECT count(*) FROM {tabla}"))  # noqa: S608 (nombres fijos de TABLAS)
        print(f"  {tabla:<28}{n:>6}")
    abiertos, reingresos, estancados = (
        await conn.execute(
            text("SELECT sum(en_curso), sum(es_reingreso), sum(estancado) FROM fact_paso_estado")
        )
    ).one()
    print(f"Pasos abiertos: {abiertos or 0} · reingresos: {reingresos or 0} · estancados: {estancados or 0}")
    en_curso, finalizados, con_deuda, deuda = (
        await conn.execute(
            text(
                "SELECT sum(en_curso), sum(finalizado), count(*) FILTER (WHERE deuda_actual > 0), "
                "coalesce(sum(deuda_actual), 0) FROM fact_estudio"
            )
        )
    ).one()
    print(
        f"Estudios en curso: {en_curso or 0} · finalizados: {finalizados or 0} · "
        f"con deuda: {con_deuda} (USD {deuda})"
    )
    sin_centro = sum(1 for c in claves.values() if c.centro_key == 0)
    particulares = sum(1 for c in claves.values() if c.obra_social_key == OBRA_SOCIAL_PARTICULAR_KEY)
    print(
        f"Estudios: {len(claves)} · centro_key = 0: {sin_centro} · "
        f"obra_social_key = 1 (Particular): {particulares}"
    )


async def main(corte: datetime) -> None:
    inicio = time.perf_counter()
    print(f"Corte: {corte.isoformat(timespec='seconds')}")
    engine = get_dw_engine()
    try:
        datos = await fuente.leer()
        async with engine.begin() as conn:
            await recrear_esquema(conn)
            await dim_fecha.cargar(conn)
            await estaticas.cargar(conn)
            mapas = await dimensiones.cargar(conn, datos, corte)
            claves = claves_por_estudio(datos, mapas)
            pasos, esperado = await fact_paso_estado.cargar(conn, datos, claves, corte)
            await fact_estudio.cargar(conn, datos, claves, pasos, corte)
            sin_pago = await fact_movimiento.cargar(conn, datos, claves, mapas)
            validaciones = await validar(conn, esperado, len(datos.estudios))
            await imprimir_resumen(conn, claves)
            await registrar_corrida(conn, corte, validaciones, time.perf_counter() - inicio)
            await conn.exec_driver_sql(PERMISOS_LECTOR)
            if sin_pago:
                print(
                    f"Aviso: {len(sin_pago)} PAGO_PACIENTE sin pago ligado "
                    f"(movimiento_financiero.id): {sin_pago}"
                )
    except ValidacionError as e:
        print("ETL FALLÓ: validaciones (se hizo rollback, el DW quedó como estaba)")
        for error in e.errores:
            print(f"  {error}")
        sys.exit(1)
    finally:
        await engine.dispose()
        await fuente.get_fuente_engine().dispose()
    print(f"ETL OK en {time.perf_counter() - inicio:.2f} s")


def _corte(valor: str | None) -> datetime:
    """AAAA-MM-DD = 00:00 de ese día en hora argentina; sin valor, ahora."""
    if valor is None:
        return datetime.now(TZ_AR)
    return datetime.combine(date.fromisoformat(valor), hora(), TZ_AR)


def _parsear() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.etl", description="Recrea y recarga el DW lisogen_dw."
    )
    parser.add_argument(
        "--corte",
        help="fecha de corte AAAA-MM-DD (00:00 hora argentina); por defecto, ahora",
    )
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(_corte(_parsear().corte)))
