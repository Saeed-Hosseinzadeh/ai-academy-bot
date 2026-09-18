# ===========================================================================
# bot/states/user_states.py
# ---------------------------------------------------------------------------
# FSM state groups for end-user flows: purchasing, lead/consultation forms,
# support tickets, and affiliate withdrawal requests.
#
# NOTE: This replaces the legacy `PaymentState` / `ConsultationForm`
# groups found in earlier iterations with the fuller, phase-2 flows
# (Purchase, LeadForm, Ticket, Withdrawal) required by the current spec.
# If any handler still imports the old names, update those imports to the
# equivalent states below (e.g. `PaymentState.selecting_gateway` ->
# `PurchaseSG.selecting_payment_method`).
# ===========================================================================

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class PurchaseSG(StatesGroup):
    """Product purchase flow: category -> product -> payment -> receipt."""

    selecting_category = State()
    selecting_product = State()
    selecting_payment_method = State()  # Zibal (IRT) or TRC20 (USDT)
    entering_discount_code = State()
    awaiting_zibal_redirect = State()  # user sent to Zibal gateway, awaiting callback
    awaiting_trc20_txid = State()  # user must submit the on-chain transaction hash
    uploading_receipt = State()  # manual/offline payment proof upload
    confirming_order = State()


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
