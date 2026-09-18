# bot/keyboards/payment_kb.py
# ---------------------------------------------------------------------------
# Inline keyboards for the purchase flow: categories, products, product
# detail, payment method, discount code, and TRC20 verification.
# All user-facing labels are in Persian.
# ---------------------------------------------------------------------------

from __future__ import annotations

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
            callback_data=f"category:{cat.id}",
        )
    builder.adjust(1)
    builder.button(
        text="🏠 بازگشت به منوی اصلی",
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
        # price is stored as Numeric; convert safely
        try:
            from decimal import Decimal
            price_decimal = Decimal(str(product.price))
            price_display = f"{price_decimal:,.0f}"
        except Exception:
            price_display = str(product.price)

        builder.button(
            text=f"🛒 {product.title} — {price_display} تومان",
            callback_data=f"product:{product.id}",
        )
    builder.adjust(1)
    builder.button(
        text="🔙 بازگشت به دسته‌بندی‌ها",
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
        callback_data=f"purchase:{product_id}",
    )
    builder.button(
        text="🔙 بازگشت به محصولات",
        callback_data=f"category:{category_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Payment method selection keyboard
# ---------------------------------------------------------------------------

def get_payment_method_kb(product_id: int) -> InlineKeyboardMarkup:
    """انتخاب روش پرداخت: ریالی (زیبال) / کریپتو (TRC20) / کد تخفیف / انصراف."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 پرداخت آنلاین (درگاه زیبال)",
        callback_data=f"pay_zibal:{product_id}",
    )
    builder.button(
        text="🪙 پرداخت با تتر — USDT (TRC20)",
        callback_data=f"pay_usdt:{product_id}",
    )
    builder.button(
        text="👛 پرداخت از کیف پول",
        callback_data=f"pay_wallet:{product_id}",
    )
    builder.button(
        text="🎟 اعمال کد تخفیف",
        callback_data=f"apply_discount:{product_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data="cancel_payment",
    )
    builder.adjust(1)
    return builder.as_markup()

# ---------------------------------------------------------------------------
# Discount code keyboards
# ---------------------------------------------------------------------------

def get_discount_input_kb(product_id: int) -> InlineKeyboardMarkup:
    """کیبورد ورود کد تخفیف: فقط دکمه لغو (متن توسط کاربر ارسال می‌شود)."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="❌ لغو",
        callback_data=f"discount:cancel:{product_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


def get_discount_applied_kb(product_id: int) -> InlineKeyboardMarkup:
    """پس از اعمال موفق کد تخفیف: ادامه به انتخاب روش پرداخت یا انصراف."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ ادامه و انتخاب روش پرداخت",
        callback_data=f"purchase:{product_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data="purchase:cancel",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# TRC20 / crypto payment keyboard
# ---------------------------------------------------------------------------

def get_trc20_payment_kb(invoice_id: int) -> InlineKeyboardMarkup:
    """صفحه پرداخت TRC20: بررسی / تأیید پرداخت و انصراف."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔄 بررسی وضعیت پرداخت",
        callback_data=f"trc20:verify:{invoice_id}",
    )
    builder.button(
        text="❌ انصراف از پرداخت",
        callback_data="purchase:cancel",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Generic cancel-only keyboard (used while awaiting free-text input)
# ---------------------------------------------------------------------------

def get_cancel_kb() -> InlineKeyboardMarkup:
    """کیبورد تک‌دکمه لغو — برای حالت‌هایی که کاربر باید متن ارسال کند."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="❌ لغو",
        callback_data="purchase:cancel",
    )
    builder.adjust(1)
    return builder.as_markup()


# ---------------------------------------------------------------------------
# Zibal payment link keyboard
# ---------------------------------------------------------------------------

def get_zibal_link_kb(pay_url: str, invoice_id: int) -> InlineKeyboardMarkup:
    """لینک درگاه زیبال به‌صورت دکمه URL + دکمه لغو."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔗 پرداخت از طریق زیبال",
        url=pay_url,
    )
    builder.button(
        text="❌ انصراف از پرداخت",
        callback_data=f"cancel_invoice:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()