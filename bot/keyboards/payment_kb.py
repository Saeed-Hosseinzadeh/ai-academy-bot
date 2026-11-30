# bot/keyboards/payment_kb.py
# ---------------------------------------------------------------------------
# Inline keyboards for the purchase flow: categories, products, product
# detail, payment method, discount code, and TRC20 verification.
# All user-facing labels are in Persian.
# ---------------------------------------------------------------------------

from __future__ import annotations

from decimal import Decimal
from typing import List

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import Category, Product


# ---------------------------------------------------------------------------
# Category keyboards
# ---------------------------------------------------------------------------

def get_categories_kb(categories: List[Category]) -> InlineKeyboardMarkup:
    """لیست دسته‌بندی‌ها + دکمه بازگشت به منوی اصلی."""
    builder = InlineKeyboardBuilder()
    for cat in categories:
        builder.button(
            text=f"📂 {cat.name}",
            style="primary",
            callback_data=f"category:{cat.id}",
        )
    builder.adjust(1)
    builder.button(
        text="🏠 بازگشت به منوی اصلی",
        style="primary",
        callback_data="goto:main_menu",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Product list keyboard
# ---------------------------------------------------------------------------

def get_products_kb(products: List[Product], category_id: int) -> InlineKeyboardMarkup:
    """لیست محصولات یک دسته‌بندی + دکمه بازگشت به دسته‌بندی‌ها."""
    builder = InlineKeyboardBuilder()
    for product in products:
        try:
            price_decimal = Decimal(str(product.price_irr))
            price_display = f"{price_decimal:,.0f}"
        except Exception:
            price_display = str(product.price_irr)

        builder.button(
            text=f"🛒 {product.title} — {price_display} تومان",
            style="primary",
            callback_data=f"select_product:{product.id}",
        )
    builder.adjust(1)
    builder.button(
        text="🔙 بازگشت به دسته‌بندی‌ها",
        style="primary",
        callback_data="goto:categories",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Product detail / purchase confirmation keyboard
# ---------------------------------------------------------------------------

def get_product_detail_kb(product_id: int, category_id: int) -> InlineKeyboardMarkup:
    """جزئیات محصول: خرید و بازگشت به لیست محصولات."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 خرید این محصول",
        style="primary",
        callback_data=f"select_product:{product_id}",
    )
    builder.button(
        text="🔙 بازگشت به محصولات",
        style="primary",
        callback_data=f"category:{category_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Payment method selection keyboard
# ---------------------------------------------------------------------------

def get_payment_method_kb(product_id: int) -> InlineKeyboardMarkup:
    """انتخاب روش پرداخت: ریالی (زیبال) / کریپتو (TRC20) / کیف پول / کد تخفیف / انصراف."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 پرداخت آنلاین (درگاه زیبال)",
        style="success",
        callback_data=f"pay_zibal:{product_id}",
    )
    builder.button(
        text="🪙 پرداخت با تتر — USDT (TRC20)",
        style="success",
        callback_data=f"pay_usdt:{product_id}",
    )
    builder.button(
        text="👛 پرداخت از کیف پول",
        style="success",
        callback_data=f"pay_wallet:{product_id}",
    )
    builder.button(
        text="🎟 اعمال کد تخفیف",
        style="primary",
        callback_data=f"apply_discount:{product_id}",
    )
    builder.button(
        text="❌ انصراف",
        style="danger",
        callback_data="cancel_payment",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Confirmation & Cancellation Keyboards
# ---------------------------------------------------------------------------

def get_confirm_payment_kb(invoice_id: int, method: str) -> InlineKeyboardMarkup:
    """کیبورد تأیید ارسال تراکنش / انصراف از پرداخت."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ پرداخت کردم / ارسال TxID",
        style="success",
        callback_data=f"confirm_payment:{invoice_id}:{method}",
    )
    builder.button(
        text="❌ انصراف از پرداخت",
        style="danger",
        callback_data=f"cancel_invoice:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


def get_zibal_link_kb(pay_url: str, invoice_id: int) -> InlineKeyboardMarkup:
    """لینک درگاه زیبال به‌صورت دکمه URL + دکمه لغو."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔗 پرداخت از طریق زیبال",
        style="success",
        url=pay_url,
    )
    builder.button(
        text="❌ انصراف از پرداخت",
        style="danger",
        callback_data=f"cancel_invoice:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


def get_cancel_kb() -> InlineKeyboardMarkup:
    """کیبورد تک‌دکمه لغو عمومی."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="❌ لغو",
        style="danger",
        callback_data="cancel_payment",
    )
    builder.adjust(1)
    return builder.as_markup()