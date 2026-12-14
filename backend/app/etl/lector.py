"""`python -m app.etl.lector`: crea (una sola vez) el rol de sólo lectura del DW, `bi_reader`.

La contraseña sale de DW_LECTURA_URL, que compose arma con BI_READER_PASSWORD: así hay una sola fuente.
Si el rol ya existe, sólo le actualiza la contraseña. Corre con el usuario administrador del DW
(DW_DATABASE_URL). Después de cada corrida, el ETL vuelve a dar SELECT sobre las tablas recreadas."""

import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings

ROL = "bi_reader"


async def main() -> None:
    url = make_url(get_settings().dw_lectura_url)
    if url.username != ROL or not url.password:
        sys.exit(f"DW_LECTURA_URL tiene que usar el usuario {ROL} con contraseña.")
    base = make_url(get_settings().dw_database_url).database
    # hide_parameters: si algo falla, el traceback no muestra la contraseña
    engine = create_async_engine(get_settings().dw_database_url, hide_parameters=True)
    try:
        async with engine.begin() as conn:
            existe = await conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :rol"), {"rol": ROL})
            verbo = "ALTER" if existe else "CREATE"
            # format(%I, %L) cita el nombre y la contraseña: no se concatena texto en el SQL
            sentencia = await conn.scalar(
                text(
                    "SELECT format('%s ROLE %I LOGIN PASSWORD %L', "
                    "CAST(:verbo AS text), CAST(:rol AS text), CAST(:pw AS text))"
                ),
                {"verbo": verbo, "rol": ROL, "pw": str(url.password)},
            )
            await conn.exec_driver_sql(str(sentencia))
            for plantilla in (
                "GRANT CONNECT ON DATABASE %I TO %I",
                "GRANT USAGE ON SCHEMA public TO %2$I",
                "GRANT SELECT ON ALL TABLES IN SCHEMA public TO %2$I",
            ):
                sentencia = await conn.scalar(
                    text("SELECT format(CAST(:p AS text), CAST(:base AS text), CAST(:rol AS text))"),
                    {"p": plantilla, "base": base, "rol": ROL},
                )
                await conn.exec_driver_sql(str(sentencia))
    finally:
        await engine.dispose()
    print(
        f"Rol {ROL}: {'contraseña actualizada' if existe else 'creado'}; CONNECT a {base}, SELECT en public."
    )


if __name__ == "__main__":
    asyncio.run(main())
