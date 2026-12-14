from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings

_dw_engine: AsyncEngine | None = None


def get_dw_engine() -> AsyncEngine:
    """Engine async del DW, aparte del de la app (misma configuración, base `lisogen_dw`)."""
    global _dw_engine
    if _dw_engine is None:
        _dw_engine = create_async_engine(get_settings().dw_database_url, pool_pre_ping=True)
    return _dw_engine
