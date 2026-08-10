from __future__ import annotations

from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from core.config import config


class AdminFilter(BaseFilter):
    def __init__(self, admin_ids: set[int] | None = None) -> None:
        self.admin_ids = admin_ids or {int(admin_id) for admin_id in config.ADMIN_IDS}

    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        if user is None:
            return False
        return user.id in self.admin_ids
