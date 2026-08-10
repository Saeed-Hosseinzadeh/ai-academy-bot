# bot/keyboards/admin_kb.py

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get_admin_main_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 آمار کلی", callback_data="admin_stats")
    builder.button(text="📞 درخواست‌های مشاوره", callback_data="admin_leads")
    builder.button(text="📦 مدیریت محصولات", callback_data="admin_products")
    builder.adjust(1)
    return builder.as_markup()


def get_admin_leads_kb(leads) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for lead in leads:
        builder.button(
            text=f"درخواست #{lead.id} - {lead.status}",
            callback_data=f"lead_view:{lead.id}",
        )
    builder.button(text="🔙 بازگشت", callback_data="admin_main")
    builder.adjust(1)
    return builder.as_markup()


def get_lead_action_kb(lead_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ پاسخ داده شد", callback_data=f"lead_status:{lead_id}:{'answered'}")
    builder.button(text="❌ رد شده", callback_data=f"lead_status:{lead_id}:{'pending_admin'}")
    builder.button(text="🔙 بازگشت", callback_data="admin_leads")
    builder.adjust(1)
    return builder.as_markup()


def get_admin_products_kb(products) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for prod in products:
        status_icon = "🟢" if prod.is_active else "🔴"
        builder.button(
            text=f"{status_icon} {prod.name}",
            callback_data=f"prod_toggle:{prod.id}",
        )
    builder.button(text="🔙 بازگشت", callback_data="admin_main")
    builder.adjust(1)
    return builder.as_markup()
