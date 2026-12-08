import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

PostCommit = Callable[[], Awaitable[Any]]
log = logging.getLogger(__name__)

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _sessionmaker


def al_confirmar(session: AsyncSession, accion: PostCommit) -> None:
    """Registra una acción a ejecutar sólo si la transacción se confirma (p. ej. mails con secretos)."""
    session.info.setdefault("post_commit", []).append(accion)


def al_revertir(session: AsyncSession, accion: PostCommit) -> None:
    session.info.setdefault("post_rollback", []).append(accion)


async def ejecutar_post_rollback(session: AsyncSession) -> None:
    acciones: list[PostCommit] = session.info.pop("post_rollback", [])
    for accion in acciones:
        try:
            await accion()
        except Exception:
            log.exception("Falló la limpieza de un archivo de una operación revertida")


async def ejecutar_post_commit(session: AsyncSession) -> None:
    session.info.pop("post_rollback", None)
    acciones: list[PostCommit] = session.info.pop("post_commit", [])
    for accion in acciones:
        await accion()


async def get_session() -> AsyncIterator[AsyncSession]:
    """Una transacción por request: commit al final, rollback ante cualquier error.

    Las acciones post-commit (mails con secretos) corren después y su log de integración se confirma
    en una segunda transacción."""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            await ejecutar_post_rollback(session)
            raise
        await ejecutar_post_commit(session)
        await session.commit()
