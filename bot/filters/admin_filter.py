from __future__ import annotations

import logging
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from core.config import config

logger = logging.getLogger(__name__)


class AdminFilter(BaseFilter):
    def __init__(self, admin_ids: set[int] | list[int] | None = None) -> None:
        self.admin_ids = set(admin_ids) if admin_ids is not None else None

    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        if user is None:
            return False

        allowed_ids = self.admin_ids if self.admin_ids is not None else set(config.ADMIN_IDS)
        is_admin = user.id in allowed_ids

        logger.info(
            "AdminFilter Check: user_id=%s | allowed_ids=%s | is_admin=%s",
            user.id,
            allowed_ids,
            is_admin,
        )

        return is_admin