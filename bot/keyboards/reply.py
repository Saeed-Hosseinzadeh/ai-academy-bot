from __future__ import annotations

from aiogram.types import ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder


def get_main_menu_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()

    # Row 1
    builder.button(text="🛍 خرید اکانت")
    builder.button(text="👤 حساب کاربری / زیرمجموعه‌گیری")

    # Row 2
    builder.button(text="📝 مشاوره تخصصی")
    builder.button(text="🎫 پشتیبانی / تیکت")

    builder.button(text="🌐 زبان")

    # Extra admin row
    if is_admin:
        builder.button(text="⚙️ پنل مدیریت")
        builder.adjust(2, 2, 1)
    else:
        builder.adjust(2, 2)

    return builder.as_markup(resize_keyboard=True, is_persistent=True)


get_main_menu = get_main_menu_keyboard

