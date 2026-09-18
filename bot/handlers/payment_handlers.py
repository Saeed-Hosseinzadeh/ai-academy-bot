# ===========================================================================
# bot/handlers/payment_handlers.py
# ---------------------------------------------------------------------------
# Phase 4 – Step 2: Payment Gateway Selection, Invoice Generation, and
# Atomic Discount Consumption for the Telegram Store Bot.
#
# Supported payment methods:
#   • Zibal (Online Gateway)
#   • USDT (TRC-20 crypto transfer)
#   • Wallet (internal user balance)
# ===========================================================================

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.reply import get_main_menu
from bot.keyboards.payment_kb import get_zibal_link_kb
from core.config import settings
from database.models import (
    DiscountCode,
    Invoice,
    InvoiceStatus,
    Order,
    OrderStatus,
    PaymentMethod,
    Product,
    User,
)
from services.zibal_api import create_zibal_payment

logger = logging.getLogger(__name__)

router = Router()


# ---------------------------------------------------------------------------
# Main Entry Point: 🛍 خرید اکانت
# ---------------------------------------------------------------------------

@router.message(F.text == "🛍 خرید اکانت")
async def handle_buy_account(
        message: Message,
        session: AsyncSession,
) -> None:
    """Show available products when user taps '🛍 خرید اکانت' from main menu."""
    result = await session.execute(
        select(Product).where(Product.is_active.is_(True))
    )
    products = result.scalars().all()

    if not products:
        await message.answer("❌ در حال حاضر هیچ محصولی برای خرید فعال نیست.")
        return

    buttons = []
    for prod in products:
        buttons.append([
            InlineKeyboardButton(
                text=f"{prod.title} — {int(prod.price):,} تومان",
                callback_data=f"select_product:{prod.id}"
            )
        ])

    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    await message.answer(
        "🛍 <b>لیست محصولات و سرویس‌های فعال:</b>\n\n"
        "لطفاً محصول مورد نظر خود را برای خرید انتخاب کنید:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("select_product:"))
async def handle_select_product(
        callback: CallbackQuery,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """User selected a product; show payment options."""
    if not callback.message:
        await callback.answer()
        return

    try:
        product_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه محصول نامعتبر است", show_alert=True)
        return

    product = await _resolve_product(product_id, session)
    if not product:
        await callback.answer("❌ محصول پیدا نشد یا غیرفعال است", show_alert=True)
        return

    await state.clear()

    await state.update_data(
        final_price_irr=str(product.price),
        final_price_usdt=str(product.price),
    )

    text = (
        f"📦 <b>{product.title}</b>\n\n"
        f"📝 <b>توضیحات:</b>\n{product.description or 'توضیحاتی ثبت نشده است.'}\n\n"
        f"💰 <b>قیمت:</b> {int(product.price):,} تومان\n\n"
        f"لطفاً روش پرداخت یا اعمال کد تخفیف را انتخاب کنید:"
    )

    await callback.message.edit_text(
        text,
        parse_mode="HTML",
        reply_markup=_get_payment_gateways_kb(product.id),
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# FSM States
# ---------------------------------------------------------------------------

class PaymentState(StatesGroup):
    """States used during the payment flow."""
    choosing_gateway = State()
    awaiting_usdt_tx = State()


# ---------------------------------------------------------------------------
# Internal constants
# ---------------------------------------------------------------------------

USDT_TRC20_ADDRESS = getattr(settings, "TRON_WALLET_ADDRESS", "YOUR_USDT_TRC20_WALLET_ADDRESS")


# ---------------------------------------------------------------------------
# Keyboard builders
# ---------------------------------------------------------------------------

def _get_payment_gateways_kb(product_id: int) -> InlineKeyboardMarkup:
    """Three payment options shown right after a product is selected / a
    discount code is applied."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💳 پرداخت آنلاین (درگاه زیبال)",
                    callback_data=f"pay_zibal:{product_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🪙 پرداخت با تتر (TRC-20)",
                    callback_data=f"pay_usdt:{product_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="👛 پرداخت از کیف پول",
                    callback_data=f"pay_wallet:{product_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎟 اعمال کد تخفیف",
                    callback_data=f"apply_discount:{product_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ انصراف",
                    callback_data="cancel_payment",
                )
            ],
        ]
    )


def _get_confirm_payment_kb(invoice_id: int, method: str) -> InlineKeyboardMarkup:
    """Confirmation / cancellation keyboard shown to the buyer."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ پرداخت کردم",
                    callback_data=f"confirm_payment:{invoice_id}:{method}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ انصراف از پرداخت",
                    callback_data=f"cancel_invoice:{invoice_id}",
                )
            ],
        ]
    )


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

async def _resolve_user(telegram_id: int, session: AsyncSession) -> User | None:
    """Return the User row for the given telegram_id, or None."""
    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    return result.scalar_one_or_none()


async def _resolve_product(product_id: int, session: AsyncSession) -> Product | None:
    result = await session.execute(
        select(Product).where(Product.id == product_id, Product.is_active.is_(True))
    )
    return result.scalar_one_or_none()


async def _get_fsm_prices(
        state: FSMContext,
        product: Product,
) -> tuple[Decimal, Decimal]:
    """
    Pull final prices from FSM state when present (discount already applied),
    otherwise fall back to the raw product price.
    """
    data = await state.get_data()

    irr_raw = data.get("final_price_irr_dec") or data.get("final_price_irr")
    usdt_raw = data.get("final_price_usdt_dec") or data.get("final_price_usdt")

    if irr_raw is not None:
        price_irr = Decimal(str(irr_raw)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    else:
        price_irr = Decimal(str(product.price)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

    if usdt_raw is not None:
        price_usdt = Decimal(str(usdt_raw)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        price_usdt = Decimal(str(product.price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return price_irr, price_usdt


async def _consume_discount_atomic(
        discount_id: int,
        session: AsyncSession,
) -> bool:
    """
    Atomically increment the usage counter on the discount code.
    """
    lock_stmt = (
        select(DiscountCode)
        .where(DiscountCode.id == discount_id)
        .with_for_update()
    )
    result = await session.execute(lock_stmt)
    discount: DiscountCode | None = result.scalar_one_or_none()

    if discount is None:
        logger.warning("_consume_discount_atomic: discount id=%s not found", discount_id)
        return False

    if discount.expires_at and discount.expires_at < datetime.now(timezone.utc):
        return False

    if discount.max_usage is not None and discount.used_count >= discount.max_usage:
        return False

    upd = (
        update(DiscountCode)
        .where(
            DiscountCode.id == discount_id,
            (
                    DiscountCode.max_usage.is_(None)
                    | (DiscountCode.used_count < DiscountCode.max_usage)
            ),
        )
        .values(used_count=DiscountCode.used_count + 1)
    )
    upd_result = await session.execute(upd)
    return upd_result.rowcount > 0


async def _create_pending_invoice(
        *,
        user: User | None,
        telegram_id: int,
        product: Product,
        amount: Decimal,
        payment_method: PaymentMethod,
        discount_id: int | None,
        session: AsyncSession,
        amount_irr: Decimal | None = None,
        amount_usdt: Decimal | None = None,
) -> Invoice:
    """
    Persist a PENDING Invoice and a corresponding PENDING Order in the same transaction.
    Automatically routes the base `amount` to `amount_irr` or `amount_usdt` based on the payment method.
    """
    if not product or not product.id:
        raise ValueError("Critical Error: Product ID is missing. Cannot create invoice.")

    if payment_method == PaymentMethod.CRYPTO:
        calc_amount_usdt = float(amount_usdt) if amount_usdt is not None else float(amount)
        calc_amount_irr = float(amount_irr) if amount_irr is not None else None
    else:
        calc_amount_irr = float(amount_irr) if amount_irr is not None else float(amount)
        calc_amount_usdt = float(amount_usdt) if amount_usdt is not None else None

    invoice = Invoice(
        telegram_id=telegram_id,
        amount=float(amount),
        amount_irr=calc_amount_irr,
        amount_usdt=calc_amount_usdt,
        status=InvoiceStatus.PENDING,
        payment_method=payment_method,
        user_id=user.id if user else None,
        discount_code_id=discount_id,
        product_id=product.id,
    )
    session.add(invoice)
    await session.flush()

    order = Order(
        status=OrderStatus.PENDING,
        quantity=1,
        unit_price=float(amount),
        total_price=float(amount),
        user_id=user.id if user else None,
        product_id=product.id,
        invoice_id=invoice.id,
    )
    session.add(order)
    return invoice


# ---------------------------------------------------------------------------
# Gateway: Zibal (Online Payment)
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("pay_zibal:"))
async def handle_pay_zibal(
        callback: CallbackQuery,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """User chose Zibal gateway payment."""
    if not callback.message or not callback.from_user:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        callback_product_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه محصول نامعتبر است", show_alert=True)
        return

    data = await state.get_data()
    state_product_id = data.get("product_id")

    if state_product_id and int(state_product_id) != callback_product_id:
        await callback.answer("❌ این فاکتور منقضی شده است. لطفاً دوباره تلاش کنید.", show_alert=True)
        await state.clear()
        await callback.message.delete()
        return

    product = await _resolve_product(callback_product_id, session)
    if not product:
        await callback.answer("❌ محصول یافت نشد یا غیرفعال است", show_alert=True)
        await state.clear()
        return

    price_irr, _ = await _get_fsm_prices(state, product)
    discount_id: int | None = data.get("applied_discount_id")
    user = await _resolve_user(callback.from_user.id, session)

    if discount_id:
        consumed = await _consume_discount_atomic(discount_id, session)
        if not consumed:
            await callback.message.edit_text(
                "❌ ظرفیت کد تخفیف در این لحظه تکمیل شده است.\n"
                "لطفاً بدون کد تخفیف ادامه دهید یا کد دیگری وارد کنید.",
                reply_markup=_get_payment_gateways_kb(callback_product_id),
            )
            await callback.answer()
            return

    try:
        invoice = await _create_pending_invoice(
            user=user,
            telegram_id=callback.from_user.id,
            product=product,
            amount=price_irr,
            payment_method=PaymentMethod.CARD,
            discount_id=discount_id,
            session=session,
        )
        await session.commit()
    except Exception as e:
        await session.rollback()
        logger.error(f"Failed to create invoice: {e}")
        await callback.answer("❌ خطای سیستمی در ایجاد فاکتور. به پشتیبانی اطلاع دهید.", show_alert=True)
        return

    # Zibal requires amounts in Rial. Assuming price_irr is in Toman.
    amount_rial = int(price_irr) * 10

    success, url_or_msg = await create_zibal_payment(
        merchant=settings.ZIBAL_MERCHANT,
        amount=amount_rial,
        callback_url=settings.ZIBAL_CALLBACK_URL,
        order_id=invoice.id
    )

    if not success:
        invoice.status = InvoiceStatus.FAILED
        if discount_id:
            await session.execute(
                update(DiscountCode)
                .where(DiscountCode.id == discount_id)
                .values(used_count=DiscountCode.used_count - 1)
            )
        await session.commit()
        await callback.message.edit_text(f"❌ خطا در اتصال به درگاه پرداخت: {url_or_msg}")
        return

    text = (
        f"💳 <b>پرداخت آنلاین (زیبال)</b>\n\n"
        f"📦 <b>محصول:</b> {product.title}\n"
        f"💰 <b>مبلغ قابل پرداخت:</b> {int(price_irr):,} تومان\n\n"
        f"برای انتقال به درگاه پرداخت روی دکمه زیر کلیک کنید:"
    )
    await callback.message.edit_text(
        text,
        reply_markup=get_zibal_link_kb(url_or_msg, invoice.id),
        parse_mode="HTML",
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# Gateway: USDT (TRC-20)
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("pay_usdt:"))
async def handle_pay_usdt(
        callback: CallbackQuery,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """User chose USDT (TRC-20) payment."""
    if not callback.message or not callback.from_user:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        callback_product_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه محصول نامعتبر است", show_alert=True)
        return

    data = await state.get_data()
    state_product_id = data.get("product_id")

    if state_product_id and int(state_product_id) != callback_product_id:
        await callback.answer("❌ این فاکتور منقضی شده است. لطفاً دوباره تلاش کنید.", show_alert=True)
        await state.clear()
        await callback.message.delete()
        return

    product = await _resolve_product(callback_product_id, session)
    if not product:
        await callback.answer("❌ محصول یافت نشد یا غیرفعال است", show_alert=True)
        await state.clear()
        return

    _, price_usdt = await _get_fsm_prices(state, product)
    discount_id: int | None = data.get("applied_discount_id")
    user = await _resolve_user(callback.from_user.id, session)

    if discount_id:
        consumed = await _consume_discount_atomic(discount_id, session)
        if not consumed:
            await callback.message.edit_text(
                "❌ ظرفیت کد تخفیف در این لحظه تکمیل شده است.\n"
                "لطفاً بدون کد تخفیف ادامه دهید.",
                reply_markup=_get_payment_gateways_kb(callback_product_id),
            )
            await callback.answer()
            return

    try:
        invoice = await _create_pending_invoice(
            user=user,
            telegram_id=callback.from_user.id,
            product=product,
            amount=price_usdt,
            payment_method=PaymentMethod.CRYPTO,
            discount_id=discount_id,
            session=session,
        )
        await session.commit()
    except Exception as e:
        await session.rollback()
        logger.error(f"Failed to create USDT invoice: {e}")
        await callback.answer("❌ خطای سیستمی در ایجاد فاکتور. به پشتیبانی اطلاع دهید.", show_alert=True)
        return

    await state.update_data(
        pending_invoice_id=invoice.id,
        pending_product_id=callback_product_id,
        pending_payment_method="usdt",
    )
    await state.set_state(PaymentState.awaiting_usdt_tx)

    text = (
        f"🪙 <b>پرداخت با تتر (TRC-20)</b>\n\n"
        f"📦 <b>محصول:</b> {product.title}\n"
        f"💵 <b>مبلغ قابل پرداخت:</b> {price_usdt} USDT\n\n"
        f"🔗 <b>آدرس کیف پول (TRC-20):</b>\n"
        f"<code>{USDT_TRC20_ADDRESS}</code>\n\n"
        f"⚠️ فقط شبکه <b>TRON (TRC-20)</b> را انتخاب کنید.\n"
        f"پس از ارسال، <b>هش تراکنش (TxID)</b> را اینجا ارسال کنید."
    )
    await callback.message.edit_text(
        text,
        reply_markup=_get_confirm_payment_kb(invoice.id, "usdt"),
        parse_mode="HTML",
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# Gateway: Wallet
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("pay_wallet:"))
async def handle_pay_wallet(
        callback: CallbackQuery,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """User chose to pay from their internal wallet balance."""
    if not callback.message or not callback.from_user:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        callback_product_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه محصول نامعتبر است", show_alert=True)
        return

    data = await state.get_data()
    state_product_id = data.get("product_id")

    if state_product_id and int(state_product_id) != callback_product_id:
        await callback.answer("❌ این فاکتور منقضی شده است. لطفاً دوباره تلاش کنید.", show_alert=True)
        await state.clear()
        await callback.message.delete()
        return

    product = await _resolve_product(callback_product_id, session)
    if not product:
        await callback.answer("❌ محصول یافت نشد یا غیرفعال است", show_alert=True)
        await state.clear()
        return

    user = await _resolve_user(callback.from_user.id, session)
    if not user:
        await callback.answer("❌ حساب کاربری شما یافت نشد. لطفاً دوباره /start بزنید.", show_alert=True)
        return

    price_irr, _ = await _get_fsm_prices(state, product)
    wallet_balance = Decimal(str(user.wallet_balance)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

    if wallet_balance < price_irr:
        shortage = price_irr - wallet_balance
        await callback.message.edit_text(
            f"👛 <b>موجودی کیف پول ناکافی</b>\n\n"
            f"موجودی فعلی: <b>{int(wallet_balance):,} تومان</b>\n"
            f"مبلغ مورد نیاز: <b>{int(price_irr):,} تومان</b>\n"
            f"کسری: <b>{int(shortage):,} تومان</b>\n\n"
            f"لطفاً روش پرداخت دیگری انتخاب کنید:",
            reply_markup=_get_payment_gateways_kb(callback_product_id),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    discount_id: int | None = data.get("applied_discount_id")

    if discount_id:
        consumed = await _consume_discount_atomic(discount_id, session)
        if not consumed:
            await callback.message.edit_text(
                "❌ ظرفیت کد تخفیف تکمیل شده است.",
                reply_markup=_get_payment_gateways_kb(callback_product_id),
            )
            await callback.answer()
            return

    try:
        invoice = await _create_pending_invoice(
            user=user,
            telegram_id=callback.from_user.id,
            product=product,
            amount=price_irr,
            payment_method=PaymentMethod.WALLET,
            discount_id=discount_id,
            session=session,
        )

        user.wallet_balance = float(wallet_balance - price_irr)
        invoice.status = InvoiceStatus.PAID
        invoice.paid_at = datetime.now(timezone.utc)

        for order in invoice.orders:
            order.status = OrderStatus.COMPLETED

        await session.commit()
    except Exception as e:
        await session.rollback()
        logger.error(f"Failed to process wallet payment: {e}")
        await callback.answer("❌ خطای سیستمی در پردازش پرداخت. به پشتیبانی اطلاع دهید.", show_alert=True)
        return

    await state.clear()

    await callback.message.edit_text(
        f"✅ <b>پرداخت از کیف پول با موفقیت انجام شد!</b>\n\n"
        f"📦 <b>محصول:</b> {product.title}\n"
        f"💰 <b>مبلغ پرداختی:</b> {int(price_irr):,} تومان\n"
        f"🧾 <b>شماره فاکتور:</b> <code>{invoice.id}</code>\n\n"
        f"موجودی جدید کیف پول شما: {int(Decimal(str(user.wallet_balance))):,} تومان",
        parse_mode="HTML",
    )
    await callback.message.answer(
        "سفارش شما ثبت شد و لایسنس/محصول به زودی برای شما ارسال می‌گردد.",
        reply_markup=get_main_menu()
    )
    await callback.answer("✅ پرداخت موفق", show_alert=False)


# ---------------------------------------------------------------------------
# TxHash submission (USDT)
# ---------------------------------------------------------------------------

@router.message(PaymentState.awaiting_usdt_tx, F.text)
async def receive_usdt_txhash(
        message: Message,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """
    User sends the USDT transaction hash.
    The invoice stays PENDING; a background verifier (TronGrid) or admin
    will validate and flip the status to PAID.
    """
    if not message.from_user:
        return

    tx_hash = (message.text or "").strip()
    if not tx_hash:
        await message.answer("❌ لطفاً هش تراکنش را ارسال کنید.")
        return

    clean_hash = tx_hash.lstrip("0x")
    if len(clean_hash) != 64 or not all(c in "0123456789abcdefABCDEF" for c in clean_hash):
        await message.answer(
            "❌ هش تراکنش معتبر به نظر نمی‌رسد.\n"
            "لطفاً TxID را از کیف پول خود کپی و ارسال کنید."
        )
        return

    data = await state.get_data()
    invoice_id: int | None = data.get("pending_invoice_id")
    if not invoice_id:
        await state.clear()
        await message.answer(
            "❌ نشست پرداخت منقضی شده است.", reply_markup=get_main_menu()
        )
        return

    invoice = await session.get(Invoice, invoice_id)
    if not invoice or invoice.status != InvoiceStatus.PENDING:
        await state.clear()
        await message.answer(
            "❌ فاکتور یافت نشد یا قبلاً پردازش شده است.",
            reply_markup=get_main_menu(),
        )
        return

    invoice.tx_hash = clean_hash
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ <b>هش تراکنش دریافت شد.</b>\n\n"
        f"🧾 <b>شماره فاکتور:</b> <code>{invoice.id}</code>\n"
        f"🔗 <b>TxID:</b> <code>{clean_hash}</code>\n\n"
        f"تراکنش شما در صف بررسی قرار گرفت. پس از تأیید اتوماتیک یا "
        f"دستی، سفارش فعال می‌شود.",
        parse_mode="HTML",
        reply_markup=get_main_menu(),
    )

    logger.info(
        "USDT tx submitted: invoice=%s user=%s tx=%s",
        invoice.id,
        message.from_user.id,
        clean_hash,
    )


# ---------------------------------------------------------------------------
# Confirm payment callback (manual "I paid" tap)
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("confirm_payment:"))
async def handle_confirm_payment_tap(
        callback: CallbackQuery,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """
    The user tapped "I paid" on the payment instructions message.
    This is a UX prompt to submit their receipt/TxID; the invoice is not
    marked PAID here – that happens after admin/automated verification.
    """
    if not callback.message:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("❌ داده نامعتبر", show_alert=True)
        return

    method = parts[2]

    if method == "usdt":
        prompt = "📋 لطفاً <b>هش تراکنش (TxID)</b> را از کیف پول خود کپی و ارسال کنید:"
        next_state = PaymentState.awaiting_usdt_tx
    else:
        await callback.answer()
        return

    await state.set_state(next_state)
    await callback.message.answer(prompt, parse_mode="HTML")
    await callback.answer()


# ---------------------------------------------------------------------------
# Cancel invoice
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("cancel_invoice:"))
async def handle_cancel_invoice(
        callback: CallbackQuery,
        state: FSMContext,
        session: AsyncSession,
) -> None:
    """
    User cancelled an in-progress payment.
    Marks the PENDING invoice as FAILED and rolls back the discount counter
    if one was consumed, so the slot is returned.
    """
    if not callback.message or not callback.from_user:
        await callback.answer()
        return

    try:
        invoice_id = int((callback.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه فاکتور نامعتبر است", show_alert=True)
        return

    invoice = await session.get(Invoice, invoice_id)
    if invoice and invoice.telegram_id == callback.from_user.id:
        if invoice.status == InvoiceStatus.PENDING:
            invoice.status = InvoiceStatus.FAILED

            if invoice.discount_code_id:
                await session.execute(
                    update(DiscountCode)
                    .where(DiscountCode.id == invoice.discount_code_id)
                    .values(used_count=DiscountCode.used_count - 1)
                )

            await session.commit()

    await state.clear()

    # Fixed ValidationError: edit_text cannot take a ReplyKeyboardMarkup
    await callback.message.edit_text("❌ فرآیند پرداخت لغو شد.")
    await callback.message.answer(
        "هر زمان آماده بودید می‌توانید مجدداً اقدام به خرید کنید.",
        reply_markup=get_main_menu(),
    )
    await callback.answer("لغو شد", show_alert=False)


# ---------------------------------------------------------------------------
# Global payment cancellation (no active invoice)
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "cancel_payment")
async def handle_cancel_payment(
        callback: CallbackQuery,
        state: FSMContext,
) -> None:
    """Generic cancel pressed before an invoice was created."""
    await state.clear()

    if callback.message:
        # Fixed ValidationError: edit_text cannot take a ReplyKeyboardMarkup
        await callback.message.edit_text("❌ فرآیند پرداخت لغو شد.")
        await callback.message.answer(
            "هر زمان آماده بودید می‌توانید مجدداً اقدام به خرید کنید.",
            reply_markup=get_main_menu(),
        )
    await callback.answer()