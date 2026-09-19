# ===========================================================================
# bot/states/admin.py
# ---------------------------------------------------------------------------
# FSM state groups for admin operations.
# ===========================================================================

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AdminBroadcastSG(StatesGroup):
    """Composing and confirming a broadcast message to all users."""
    entering_content = State()
    entering_caption = State()
    selecting_audience = State()
    confirming_broadcast = State()


class AdminProductSG(StatesGroup):
    """Admin product catalog state group with dual-currency support."""
    entering_title = State()
    selecting_category = State()
    entering_price_irr = State()
    entering_price_usdt = State()
    entering_description = State()
    uploading_license_keys = State()
    confirming_product = State()


class AdminDiscountSG(StatesGroup):
    """Creating a new discount code."""
    entering_code_name = State()
    selecting_discount_type = State()
    entering_discount_value = State()
    entering_usage_limit = State()
    entering_expiration_date = State()
    confirming_discount = State()


class AdminUserManageSG(StatesGroup):
    """Searching and managing a user."""
    entering_search_query = State()
    selecting_action = State()
    entering_balance_adjustment = State()
    confirming_ban = State()
    confirming_unban = State()


class AddLicenseSG(StatesGroup):
    """Bulk license key upload state group."""
    licenses_text = State()
    confirming = State()


class AddProductSG(StatesGroup):
    """Standalone product creation state group."""
    title = State()
    description = State()
    price_irr = State()
    price_usdt = State()


class EditProductSG(StatesGroup):
    """Product editing state group."""
    title = State()
    description = State()
    price_irr = State()
    price_usdt = State()


class BroadcastSG(StatesGroup):
    """General broadcast state group."""
    message = State()
    confirm = State()