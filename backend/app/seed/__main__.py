"""`python -m app.seed`: vacía la base y recarga los datos de ejemplo.

`python -m app.seed bi`: sólo en la base lisogen_bi, agrega ~600 Estudios con fechas escalonadas para el DW
de BI (ver app/seed/bi.py).

`python -m app.seed grabacion`: vacía la base y carga sólo catálogos y un usuario por rol del personal, sin
Pacientes ni Estudios, para grabar el recorrido de un único Estudio desde el alta del Paciente."""

import asyncio
import sys

from app.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.integrations.registro import Adaptadores, Integraciones
from app.seed.cargar import cargar, cargar_grabacion, vaciar
from app.seed.datos import (
    EMAIL_PACIENTE_GRABACION,
    PASSWORD_DEMO,
    USUARIOS,
    USUARIOS_EXTRA,
    USUARIOS_GRABACION,
)
from app.seed.estudios import cargar_estudios


async def main() -> None:
    # El seed arma Presupuestos, Autorizaciones, Cupones y retiros de FedEx de ejemplo:
    # no debe crear nada en las APIs reales.
    settings = get_settings().model_copy(
        update={
            "apigen_modo": "mock",
            "cupones_modo": "mock",
            "obras_sociales_modo": "mock",
            "fedex_modo": "mock",
        }
    )
    async with get_sessionmaker()() as session, session.begin():
        await vaciar(session)
        await cargar(session)
        await cargar_estudios(session, Integraciones(session, Adaptadores(settings)))
    await get_engine().dispose()
    print("Seed cargado. Usuarios demo (contraseña " + PASSWORD_DEMO + "):")
    for u in [*USUARIOS, *USUARIOS_EXTRA]:
        print(f"  {u.rol.value:<16} {u.email}")


async def grabacion() -> None:
    async with get_sessionmaker()() as session, session.begin():
        await vaciar(session)
        await cargar_grabacion(session)
    await get_engine().dispose()
    print(f"Seed de grabación cargado, sin Pacientes ni Estudios. Usuarios (contraseña {PASSWORD_DEMO}):")
    for u in USUARIOS_GRABACION:
        print(f"  {u.rol.value:<16} {u.email}")
    print(f"Dá de alta al Paciente desde el Médico Tratante con el mail {EMAIL_PACIENTE_GRABACION}.")


if __name__ == "__main__":
    if sys.argv[1:] == ["grabacion"]:
        asyncio.run(grabacion())
    elif sys.argv[1:] == ["bi"]:
        from app.seed import bi

        asyncio.run(bi.main())
    elif sys.argv[1:]:
        sys.exit("Uso: python -m app.seed [grabacion | bi]")
    else:
        asyncio.run(main())
