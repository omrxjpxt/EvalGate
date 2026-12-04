from collections.abc import AsyncIterator

from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings


def build_engine(
    database_url: str | None = None,
    *,
    use_null_pool: bool = False,
) -> AsyncEngine:
    url = database_url or get_settings().database_url.get_secret_value()
    if use_null_pool:
        return create_async_engine(url, poolclass=NullPool)
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )


engine: AsyncEngine = build_engine()
AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield an async SQLAlchemy session for FastAPI endpoints."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def check_postgres(session: AsyncSession) -> bool:
    """Return True if PostgreSQL answers SELECT 1 cleanly."""
    result = await session.execute(text("SELECT 1"))
    return result.scalar() == 1
