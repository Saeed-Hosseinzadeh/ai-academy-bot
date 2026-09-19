# ===========================================================================
# bot/keyboards/inline.py
# ---------------------------------------------------------------------------
# Inline keyboards used across user-facing handlers.
# ===========================================================================

from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


# ===========================================================================
# Generic / shared keyboards
# ===========================================================================
def get_cancel_inline_keyboard(callback_data: str = "cancel_payment") -> InlineKeyboardMarkup:
    """Single 'cancel' button used inside FSM input steps."""
    builder = InlineKeyboardBuilder()
    builder.button(text="❌ انصراف", callback_data=callback_data)
    builder.adjust(1)
    return builder.as_markup()


def get_back_inline_keyboard(callback_data: str = "goto:main_menu") -> InlineKeyboardMarkup:
    """Single 'back' button, defaults to returning to the main menu."""
    builder = InlineKeyboardBuilder()
    builder.button(text="🔙 بازگشت", callback_data=callback_data)
    builder.adjust(1)
    return builder.as_markup()


# ===========================================================================
# Wallet / Affiliate menu
# ===========================================================================
def wallet_keyboard() -> InlineKeyboardMarkup:
    """Main wallet / affiliate menu keyboard."""
    builder = InlineKeyboardBuilder()
    builder.button(text="💰 افزایش اعتبار", callback_data="wallet_deposit")
    builder.button(text="📤 درخواست برداشت", callback_data="wallet_withdraw")
    builder.button(text="📊 آمار زیرمجموعه‌ها", callback_data="wallet_stats")
    builder.button(text="🔙 بازگشت به منوی اصلی", callback_data="goto:main_menu")
    builder.adjust(1, 1, 1, 1)
    return builder.as_markup()


# ===========================================================================
# Withdrawal FSM keyboards
# ===========================================================================
def payout_method_keyboard() -> InlineKeyboardMarkup:
    """Select the payout method for a withdrawal request."""
    builder = InlineKeyboardBuilder()
    builder.button(text="💠 TRC20 (ترون)", callback_data="payout_trc20")
    builder.button(text="🏦 شماره شبا", callback_data="payout_sheba")
    builder.button(text="❌ انصراف", callback_data="cancel_payment")
    builder.adjust(1, 1, 1)
    return builder.as_markup()


def confirm_withdrawal_keyboard() -> InlineKeyboardMarkup:
    """Final confirmation step for a withdrawal request."""
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ تأیید درخواست", callback_data="confirm_withdraw")
    builder.button(text="❌ انصراف", callback_data="cancel_payment")
    builder.adjust(1, 1)
    return builder.as_markup()