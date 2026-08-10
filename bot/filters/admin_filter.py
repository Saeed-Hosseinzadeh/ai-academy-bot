from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message
from core.config import config


class AdminFilter(BaseFilter):

  async def __call__(self, event: Message | CallbackQuery) -> bool:
    user_id = event.from_user.id if event.from_user else None
    return user_id in config.ADMIN_IDS