# ===========================================================================
# bot/middlewares/ban_check.py
# ---------------------------------------------------------------------------
# BanCheckMiddleware
#
#   - Inherits from aiogram.BaseMiddleware.
#   - Reads the ORM user injected by DbSessionMiddleware from `data["user"]`.
#   - If `db_user.is_banned` is True:
#       * Answers the callback query (show_alert) OR sends a plain
#         message notifying the user they are blocked.
#       * Returns early WITHOUT invoking the handler.
#
# This middleware MUST be registered AFTER DbSessionMiddleware so that
# `data["user"]` is populated.
# ===========================================================================

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject

from database.models import User

logger = logging.getLogger(__name__)

BANNED_TEXT = {
    CallbackQuery: "⛔️ دسترسی شما به ربات مسدود شده است.",
    Message: "⛔️ دسترسی شما به ربات مسدود شده است.",
}


class BanCheckMiddleware(BaseMiddleware):
    """
    Rejects updates coming from banned users before they reach any handler.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        db_user: User | None = data.get("user")

        if db_user is None or not db_user.is_banned:
            return await handler(event, data)

        logger.info("Blocked banned user: telegram_id=%s", db_user.telegram_id)

        try:
            if isinstance(event, CallbackQuery):
                await event.answer(
                    "⛔️ دسترسی شما به ربات مسدود شده است.",
                    show_alert=True,
                )
            elif isinstance(event, Message):
                await event.answer(BANNED_TEXT[Message])
        except TelegramAPIError:
            # User may have blocked the bot or the update may be stale.
            logger.debug("Failed to notify banned user %s", db_user.telegram_id)

        # Do NOT pass execution to the handler.
        return None
