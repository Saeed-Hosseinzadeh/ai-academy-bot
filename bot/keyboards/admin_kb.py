# bot/keyboards/admin_kb.py

from __future__ import annotations

from typing import Sequence
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import ConsultationLead, Product


def get_admin_main_kb() -> InlineKeyboardMarkup:
    """کیبورد منوی اصلی پنل مدیریت"""
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 آمار و گزارشات", callback_data="admin_stats")
    builder.button(text="📦 مدیریت محصولات", callback_data="admin_products")
    builder.button(text="🔑 مدیریت لایسنس‌ها", callback_data="admin_licenses_main")
    builder.button(text="📞 درخواست‌های مشاوره", callback_data="admin_leads")
    builder.button(text="📤 درخواست‌های برداشت", callback_data="admin_withdrawals")
    builder.button(text="📢 ارسال پیام همگانی", callback_data="admin_broadcast")
    builder.button(text="👤 مدیریت کاربر", callback_data="admin_manage_user")

    builder.adjust(2, 2, 2)
    return builder.as_markup()


def get_admin_products_kb(products: Sequence[Product]) -> InlineKeyboardMarkup:
    """لیست محصولات جهت انتخاب در پنل مدیریت"""
    builder = InlineKeyboardBuilder()

    for product in products:
        status_icon = "🟢" if product.is_active else "🔴"
        builder.button(
            text=f"{status_icon} {product.title}",
            callback_data=f"prod_manage:{product.id}"
        )

    builder.button(text="➕ افزودن محصول جدید", callback_data="prod_add")
    builder.button(text="🔙 بازگشت به منوی اصلی", callback_data="admin_main")

    builder.adjust(1)
    return builder.as_markup()


def get_product_manage_kb(product_id: int, is_active: bool) -> InlineKeyboardMarkup:
    """کیبورد مدیریت تک محصول (ویرایش، تغییر وضعیت، افزودن لایسنس و حذف)"""
    builder = InlineKeyboardBuilder()

    builder.button(text="✏️ ویرایش نام", callback_data=f"prod_edit_name:{product_id}")
    builder.button(text="📝 ویرایش توضیحات", callback_data=f"prod_edit_desc:{product_id}")
    builder.button(text="💵 ویرایش قیمت ریالی", callback_data=f"prod_edit_irr:{product_id}")
    builder.button(text="🪙 ویرایش قیمت تتری", callback_data=f"prod_edit_usdt:{product_id}")

    status_text = "🔴 غیرفعال‌سازی" if is_active else "🟢 فعال‌سازی"
    builder.button(text=status_text, callback_data=f"prod_toggle:{product_id}")

    builder.button(text="🔑 افزودن لایسنس", callback_data=f"lic_add_to:{product_id}")
    builder.button(text="🗑️ حذف کامل محصول", callback_data=f"prod_delete_ask:{product_id}")
    builder.button(text="🔙 بازگشت به لیست محصولات", callback_data="admin_products")

    builder.adjust(2, 2, 1, 1, 1, 1)
    return builder.as_markup()


def get_licenses_select_product_kb(products: Sequence[Product]) -> InlineKeyboardMarkup:
    """انتخاب محصول جهت مشاهده یا افزودن لایسنس"""
    builder = InlineKeyboardBuilder()

    for product in products:
        builder.button(
            text=f"📦 {product.title}",
            callback_data=f"lic_prod_select:{product.id}"
        )

    builder.button(text="🔙 بازگشت به منوی اصلی", callback_data="admin_main")
    builder.adjust(1)
    return builder.as_markup()


def get_admin_leads_kb(leads: Sequence[ConsultationLead]) -> InlineKeyboardMarkup:
    """لیست درخواست‌های مشاوره"""
    builder = InlineKeyboardBuilder()

    for lead in leads:
        status_val = lead.status.value if hasattr(lead.status, "value") else str(lead.status)
        contact_info = lead.phone or lead.full_name or "بدون شماره"
        builder.button(
            text=f"📞 #{lead.id} - {contact_info} ({status_val})",
            callback_data=f"lead_view:{lead.id}"
        )

    builder.button(text="🔙 بازگشت به منوی اصلی", callback_data="admin_main")
    builder.adjust(1)
    return builder.as_markup()


def get_lead_action_kb(lead_id: int) -> InlineKeyboardMarkup:
    """تغییر وضعیت درخواست مشاوره"""
    builder = InlineKeyboardBuilder()

    builder.button(text="✅ بررسی شد", callback_data=f"lead_status:{lead_id}:DONE")
    builder.button(text="⏳ در حال بررسی", callback_data=f"lead_status:{lead_id}:IN_PROGRESS")
    builder.button(text="❌ رد شده", callback_data=f"lead_status:{lead_id}:REJECTED")
    builder.button(text="🔙 بازگشت به درخواست‌ها", callback_data="admin_leads")

    builder.adjust(2, 1, 1)
    return builder.as_markup()


def get_broadcast_confirm_kb() -> InlineKeyboardMarkup:
    """تایید ارسال پیام همگانی"""
    builder = InlineKeyboardBuilder()

    builder.button(text="✅ تایید و ارسال همگانی", callback_data="broadcast_confirm")
    builder.button(text="❌ انصراف", callback_data="admin_main")

    builder.adjust(1)
    return builder.as_markup()


def get_cancel_kb() -> InlineKeyboardMarkup:
    """دکمه عمومی انصراف و بازگشت به پنل اصلی"""
    builder = InlineKeyboardBuilder()
    builder.button(text="❌ انصراف", callback_data="admin_main")
    return builder.as_markup()
