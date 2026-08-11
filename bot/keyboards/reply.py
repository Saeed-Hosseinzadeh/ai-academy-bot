from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder


def get_main_menu(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """ساخت منوی اصلی ربات"""
    builder = ReplyKeyboardBuilder()

    builder.button(text="📚 محصولات و دوره‌ها")
    builder.button(text="🔍 پیگیری پرداخت")
    builder.button(text="🎓 درخواست مشاوره")
    builder.button(text="🔗 لینک دعوت من")

    if is_admin:
        builder.button(text="⚙️ پنل مدیریت")

    builder.adjust(2, 2, 1) if is_admin else builder.adjust(2, 2)
    return builder.as_markup(resize_keyboard=True)


def get_phone_request_kb() -> ReplyKeyboardMarkup:
    """کیبورد دریافت شماره تلفن همراه"""
    builder = ReplyKeyboardBuilder()
    builder.button(text="📱 ارسال شماره موبایل", request_contact=True)
    builder.button(text="❌ انصراف")
    builder.adjust(1)
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=True)