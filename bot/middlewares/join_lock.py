# ===========================================================================
# bot/middlewares/join_lock.py
# ---------------------------------------------------------------------------
# JoinLockMiddleware
# ===========================================================================

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
)

from core.config import settings
from database.models import User, UserRole

logger = logging.getLogger(__name__)

# Callback data used by the "I have joined" button.
CHECK_JOIN_CALLBACK = "check_join"

# Membership statuses that count as "joined".
ALLOWED_STATUSES = {
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.CREATOR,
}

JOIN_PROMPT_TEXT = (
    "⚠️ <b>دسترسی محدود است</b>\n\n"
    "برای استفاده از خدمات ربات، ابتدا باید در کانال رسمی ما عضو شوید.\n"
    "پس از عضویت، روی دکمه <b>«تایید عضویت»</b> کلیک کنید."
)


class JoinLockMiddleware(BaseMiddleware):
    """
    Forces users to join a mandatory channel before using the bot.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        channel = getattr(settings, "REQUIRED_CHANNEL", None)
        if not channel:
            # Lock not configured -> no enforcement.
            return await handler(event, data)

        db_user: User | None = data.get("user")
        from_user = data.get("event_from_user")
        bot: Bot | None = data.get("bot")

        if not from_user or not bot:
            # System updates (no real sender) are not subject to the lock.
            return await handler(event, data)

        # Admission exemptions -----------------------------------------------
        if self._is_admin(from_user.id, db_user):
            return await handler(event, data)

        # Live membership check ----------------------------------------------
        try:
            member = await bot.get_chat_member(
                chat_id=channel, user_id=from_user.id
            )
            if member.status in ALLOWED_STATUSES:
                return await handler(event, data)
        except TelegramAPIError as exc:
            # Bot lacks permissions or channel is misconfigured.
            # To avoid locking everyone out, fail open (let the update through).
            logger.warning(
                "Channel membership check failed for user %s on %s: %s",
                from_user.id,
                channel,
                exc,
            )
            return await handler(event, data)

        # Not a member -> show join prompt and block the handler. ------------
        logger.info(
            "Blocking user %s from channel %s (missing membership).",
            from_user.id,
            channel,
        )
        return await self._send_join_prompt(event, bot, channel)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _is_admin(user_id: int, db_user: User | None) -> bool:
        if user_id in settings.ADMIN_IDS:
            return True
        if db_user is not None and db_user.role == UserRole.ADMIN:
            return True
        return False

    @staticmethod
    def _is_check_join_callback(event: TelegramObject) -> bool:
        return (
            isinstance(event, CallbackQuery)
            and event.data == CHECK_JOIN_CALLBACK
        )

    @staticmethod
    async def _send_join_prompt(
        event: TelegramObject,
        bot: Bot,
        channel: str,
    ) -> None:
        """Notify the user they must join the channel, then block execution."""
        username = channel.replace("@", "")
        if username and not username.startswith("-"):
            channel_url = f"https://t.me/{username}"
        else:
            # channel is a raw chat id (e.g. "-10012345"); no link possible.
            channel_url = "https://t.me/"

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="📢 عضویت در کانال",
                        url=channel_url,
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text="✅ تایید عضویت",
                        callback_data=CHECK_JOIN_CALLBACK,
                    ),
                ],
            ]
        )

        try:
            if isinstance(event, Message):
                await event.answer(
                    JOIN_PROMPT_TEXT,
                    reply_markup=keyboard,
                    parse_mode="HTML"
                )
            elif isinstance(event, CallbackQuery):
                await event.answer(
                    "⚠️ لطفاً ابتدا در کانال عضو شوید.",
                    show_alert=True,
                )
                if event.message:
                    await event.message.answer(
                        JOIN_PROMPT_TEXT,
                        reply_markup=keyboard,
                        parse_mode="HTML"
                    )
        except TelegramAPIError:
            logger.debug("Failed to send join prompt.", exc_info=True)

        # Return None -> handler is never invoked.
        return None