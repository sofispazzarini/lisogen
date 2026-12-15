"""Engine de lectura del DW con el rol bi_reader (sólo SELECT), aparte del de la app y del del ETL."""

from collections.abc import AsyncIterator
from typing import Annotated

from asyncpg import PostgresError
from fastapi import Depends
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.config import get_settings
from app.domain.errores import ErrorNegocio

_engine: AsyncEngine | None = None


def get_lectura_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(get_settings().dw_lectura_url, pool_pre_ping=True, hide_parameters=True)
    return _engine


async def conexion_dw() -> AsyncIterator[AsyncConnection]:
    """Una transacción de sólo lectura por request (el rol ya no puede escribir: es una segunda barrera)."""
    try:
        conn = await get_lectura_engine().connect()
    # asyncpg deja pasar sin envolver los errores de autenticación (rol inexistente, contraseña inválida)
    except (OSError, SQLAlchemyError, PostgresError) as e:
        raise ErrorNegocio(
            "DW_NO_DISPONIBLE", "El tablero no está disponible: no se pudo leer el DW.", status=503
        ) from e
    try:
        async with conn.begin():
            await conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            yield conn
    finally:
        await conn.close()


ConexionDW = Annotated[AsyncConnection, Depends(conexion_dw)]
