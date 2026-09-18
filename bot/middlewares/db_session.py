# ===========================================================================
# bot/middlewares/db_session.py
# ---------------------------------------------------------------------------
# DbSessionMiddleware
#
#   - Inherits from aiogram.BaseMiddleware.
#   - Opens a transactional AsyncSession via `get_db_session()` from
#     core.database for every Telegram update.
#   - Injects the AsyncSession into `data["session"]`.
#   - If the update carries a Telegram user (event.from_user):
#       * Upserts the User row in PostgreSQL by `telegram_id`.
#       * Syncs `username` / `full_name` when the profile data changed.
#       * Injects the ORM-returned User instance into `data["user"]`.
#
# This middleware MUST be registered FIRST (outermost) so that both
# BanCheckMiddleware and JoinLockMiddleware can rely on `data["user"]`.
# ===========================================================================

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User as TelegramUser
from sqlalchemy import select

from core.database import get_db_session
from database.models import User

logger = logging.getLogger(__name__)


class DbSessionMiddleware(BaseMiddleware):
    """
    Per-update database session + Telegram user upsert middleware.

    Provides:
        data["session"]  -> AsyncSession (open for the lifetime of the update)
        data["user"]     -> ORM User instance (or None if no from_user)
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with get_db_session() as session:
            data["session"] = session
            data["user"] = None

            from_user: TelegramUser | None = getattr(event, "from_user", None)
            if from_user is not None:
                db_user = await self._upsert_user(session, from_user)
                data["user"] = db_user

            return await handler(event, data)

    async def _upsert_user(
        self, session, from_user: TelegramUser
    ) -> User:
        """Return the ORM User row for this telegram user, creating/updating it."""
        result = await session.execute(
            select(User).where(User.telegram_id == from_user.id)
        )
        db_user = result.scalar_one_or_none()

        if db_user is None:
            db_user = User(
                telegram_id=from_user.id,
                username=from_user.username,
                full_name=from_user.full_name,
                is_active=True,
                is_banned=False,
            )
            session.add(db_user)
            logger.info("Registered new user: telegram_id=%s", from_user.id)
        else:
            # Sync mutable profile fields only when they actually changed.
            if db_user.username != from_user.username:
                db_user.username = from_user.username
            if db_user.full_name != from_user.full_name:
                db_user.full_name = from_user.full_name

        # Commit inside the update transaction so the whole update is atomic.
        await session.commit()

        # Refresh so relationship attributes / defaults are fully populated.
        await session.refresh(db_user)
        return db_user
