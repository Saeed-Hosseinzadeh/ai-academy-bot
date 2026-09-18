# ===========================================================================
# bot/filters/admin_filter.py
# ---------------------------------------------------------------------------
# IsAdmin
#
#   - Custom aiogram Filter that grants access to admin-only handlers.
#   - An update sender is considered an admin if EITHER:
#       1. Their Telegram user id is present in `settings.ADMIN_IDS`
#          (the "hardcoded" super-admin list from environment config), OR
#       2. The ORM `User` row injected into `data["user"]` by
#          DbSessionMiddleware has `role == UserRole.ADMIN`
#          (the "promoted via database" admin path).
#
#   - The filter never queries the database itself: it relies entirely on
#     `data["user"]`, which is populated upstream by DbSessionMiddleware.
#     If that key is missing (middleware not registered, or a non-user
#     update such as a poll answer with no from_user), the filter falls
#     back to the raw `event.from_user.id` check against ADMIN_IDS only.
# ===========================================================================

from __future__ import annotations

from typing import Any

from aiogram.filters import Filter
from aiogram.types import TelegramObject

from core.config import settings
from database.models import User, UserRole


class IsAdmin(Filter):
    """
    Grants access when the update sender is a configured or database admin.

    Usage:
        @router.message(Command("panel"), IsAdmin())
        async def admin_panel(message: Message) -> None:
            ...
    """

    async def __call__(self, event: TelegramObject, **data: Any) -> bool:
        user_id = self._resolve_user_id(event, data)
        if user_id is None:
            return False

        if user_id in settings.ADMIN_IDS:
            return True

        db_user: User | None = data.get("user")
        if db_user is not None and db_user.role == UserRole.ADMIN:
            return True

        return False

    @staticmethod
    def _resolve_user_id(event: TelegramObject, data: dict[str, Any]) -> int | None:
        """Prefer the aiogram-provided event_from_user, fall back to event.from_user."""
        from_user = data.get("event_from_user") or getattr(event, "from_user", None)
        return from_user.id if from_user is not None else None
