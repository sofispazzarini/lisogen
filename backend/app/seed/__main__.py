"""`python -m app.seed`: vacía la base y recarga los datos de ejemplo."""

import asyncio

from app.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.integrations.registro import Adaptadores, Integraciones
from app.seed.cargar import cargar, vaciar
from app.seed.datos import PASSWORD_DEMO, USUARIOS, USUARIOS_EXTRA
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


if __name__ == "__main__":
    asyncio.run(main())
    