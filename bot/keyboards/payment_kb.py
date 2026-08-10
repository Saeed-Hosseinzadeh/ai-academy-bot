# bot/keyboards/payment_kb.py

from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get_payment_methods_kb(invoice_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 پرداخت ریالی (زیبال)",
        callback_data=f"pay_method:zibal:{invoice_id}",
    )
    builder.button(
        text="💎 پرداخت USDT-TRC20",
        callback_data=f"pay_method:usdt:{invoice_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data=f"pay_cancel:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


def get_zibal_pay_kb(payment_url: str, invoice_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🌐 ورود به درگاه پرداخت",
        url=payment_url,
    )
    builder.button(
        text="✅ بررسی وضعیت پرداخت",
        callback_data=f"check_zibal:{invoice_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data=f"pay_cancel:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


def get_usdt_payment_kb(invoice_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🧾 ثبت TXID",
        callback_data=f"submit_txid:{invoice_id}",
    )
    builder.button(
        text="🔍 بررسی خودکار تراکنش",
        callback_data=f"check_usdt:{invoice_id}",
    )
    builder.button(
        text="❌ انصراف",
        callback_data=f"pay_cancel:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()


def get_invoice_actions_kb(invoice_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💳 انتخاب روش پرداخت",
        callback_data=f"invoice_pay:{invoice_id}",
    )
    builder.button(
        text="❌ لغو فاکتور",
        callback_data=f"pay_cancel:{invoice_id}",
    )
    builder.adjust(1)
    return builder.as_markup()
