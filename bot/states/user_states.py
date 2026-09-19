# ===========================================================================
# bot/states/user_states.py
# ---------------------------------------------------------------------------
# FSM state groups for end-user flows: purchasing, lead/consultation forms,
# support tickets, wallet operations, and affiliate withdrawal requests.
# ===========================================================================

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class PurchaseSG(StatesGroup):
    """Product purchase flow: category -> product -> payment -> receipt."""

    selecting_category = State()
    selecting_product = State()
    selecting_payment_method = State()  # Zibal (IRT), TRC20 (USDT), or Wallet
    entering_discount_code = State()
    awaiting_zibal_redirect = State()  # user sent to Zibal gateway, awaiting callback
    awaiting_trc20_txid = State()  # user must submit the on-chain transaction hash
    awaiting_usdt_tx = State()  # alias state for USDT TxID submission
    uploading_receipt = State()  # manual/offline payment proof upload
    confirming_order = State()


# Legacy & Handler compatibility alias
PaymentState = PurchaseSG


class WalletSG(StatesGroup):
    """Wallet deposit / top-up flow."""

    entering_deposit_amount = State()
    selecting_deposit_method = State()
    awaiting_deposit_payment = State()


class LeadFormSG(StatesGroup):
    """Multi-step consultation / lead-capture form."""

    entering_full_name = State()
    entering_phone_number = State()
    entering_work_or_goal = State()  # business/work details or consultation goal
    entering_preferred_time = State()
    confirming_submission = State()


class TicketSG(StatesGroup):
    """Support ticket submission flow."""

    entering_subject = State()
    entering_description = State()
    uploading_attachments = State()  # optional; user may skip
    confirming_ticket = State()


class WithdrawalSG(StatesGroup):
    """Affiliate/referral balance withdrawal request flow."""

    entering_amount = State()
    selecting_payout_method = State()  # TRC20 (USDT) or Sheba (IBAN)
    entering_trc20_address = State()
    entering_sheba_number = State()
    confirming_withdrawal = State()