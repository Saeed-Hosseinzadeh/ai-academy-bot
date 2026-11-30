"""
database/session.py

Manages the async SQLAlchemy engine and session factory.
All configuration is passed as parameters -- no direct config imports.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from database.models import Base


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

def build_engine(database_url: str, echo: bool = False) -> AsyncEngine:
    """Create and return an AsyncEngine from the given URL."""
    return create_async_engine(
        database_url,
        echo=echo,
        pool_pre_ping=True,
        **({} if database_url.startswith("sqlite") else {"pool_size": 10, "max_overflow": 20}),
        pool_recycle=1800,
    )


# ---------------------------------------------------------------------------
# Session factory
# ---------------------------------------------------------------------------

def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return a session factory bound to *engine*."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )


# ---------------------------------------------------------------------------
# Dependency / context-manager helper
# ---------------------------------------------------------------------------

@asynccontextmanager
async def get_db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """
    Async context manager that yields an ``AsyncSession`` and
    handles commit / rollback automatically.

    Usage::

        async with get_db_session(session_factory) as session:
            result = await session.execute(...)
    """
    async with session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ---------------------------------------------------------------------------
# Init / teardown
# ---------------------------------------------------------------------------

async def init_db(engine: AsyncEngine) -> None:
    """
    Create all tables that are registered on ``Base.metadata``.
    In production you should use Alembic migrations instead;
    this helper is kept for development / testing convenience.
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_db(engine: AsyncEngine) -> None:
    """Dispose the connection pool and release all resources."""
    await engine.dispose()
