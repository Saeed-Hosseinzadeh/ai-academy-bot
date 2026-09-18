"""
core/database.py

Application-level database bindings.

Imports the engine/session factories from database.session and exposes
convenience wrappers used across the application.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from database.session import (
    build_engine,
    build_session_factory,
    close_db as _close_db,
    get_db_session as _get_db_session,
    init_db as _init_db,
)

# ---------------------------------------------------------------------------
# Global singletons — created once at import time.
# ---------------------------------------------------------------------------

engine = build_engine(settings.DATABASE_URL, echo=settings.DEBUG)

# تعریف نام مورد نیاز main.py و متغیر قبلی جهت سازگاری کامل
async_session_factory = build_session_factory(engine)
async_session_maker = async_session_factory


# ---------------------------------------------------------------------------
# Session helper
# ---------------------------------------------------------------------------

@asynccontextmanager
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield a transactional AsyncSession using the application session factory."""
    async with _get_db_session(async_session_factory) as session:
        yield session


# ---------------------------------------------------------------------------
# Lifecycle helpers
# ---------------------------------------------------------------------------

async def init_db() -> None:
    """Create all tables and run startup checks against the application engine."""
    await _init_db(engine)


async def close_db() -> None:
    """Dispose of the application engine connection pool on shutdown."""
    await _close_db(engine)