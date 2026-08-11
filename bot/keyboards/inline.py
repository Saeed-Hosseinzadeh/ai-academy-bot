from __future__ import annotations

from typing import List
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from database.models import Product


def get_products_kb(products: List[Product]) -> InlineKeyboardMarkup:
    """ساخت کیبورد شیشه‌ای لیست محصولات"""
    builder = InlineKeyboardBuilder()
    for product in products:
        # تبدیل قیمت ریالی دیتابیس به تومان جهت نمایش
        price_toman = product.price_irr // 10

        builder.button(
            text=f"🛒 {product.name} - {price_toman:,} تومان",
            callback_data=f"buy_{product.id}",
        )
    builder.adjust(1)
    return builder.as_markup()


def get_payment_gateways_kb(product_id: int) -> InlineKeyboardMarkup:
    """ساخت کیبورد انتخاب درگاه پرداخت (زیبال / ترون)"""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 پرداخت ریالی (زیبال)",
        callback_data=f"pay_zibal_{product_id}",
    )
    builder.button(
        text="🪙 پرداخت با تتر (USDT - TRC20)",
        callback_data=f"pay_tron_{product_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data="cancel_payment",
    )
    builder.adjust(1)
    return builder.as_markup()