from __future__ import annotations

from typing import Any, List
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get_products_kb(products: List[Any]) -> InlineKeyboardMarkup:
    """ساخت کیبورد شیشه‌ای لیست محصولات"""
    builder = InlineKeyboardBuilder()
    for product in products:
        title = getattr(product, "title", getattr(product, "name", "محصول"))
        price = getattr(product, "price", 0)
        prod_id = getattr(product, "id", 0)

        builder.button(
            text=f"🛒 {title} - {price:,} تومان",
            callback_data=f"prod_{prod_id}",
        )
    builder.adjust(1)
    return builder.as_markup()


def get_payment_gateways_kb(invoice_id: int) -> InlineKeyboardMarkup:
    """ساخت کیبورد انتخاب درگاه پرداخت (زیبال / ترون)"""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 پرداخت ریالی (زیبال)",
        callback_data=f"pay_zibal_{invoice_id}",
    )
    builder.button(
        text="🪙 پرداخت با تتر (USDT - TRC20)",
        callback_data=f"pay_tron_{invoice_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data="cancel_payment",
    )
    builder.adjust(1)
    return builder.as_markup()