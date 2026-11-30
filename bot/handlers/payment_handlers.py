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
from datetime import datetime, timedelta, timezone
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
from sqlalchemy import func, select, update
from services.payment_settlement import notify_delivery, settle_invoice
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.reply import get_main_menu
from bot.keyboards.payment_kb import (
    get_payment_method_kb,
    get_confirm_payment_kb,
    get_zibal_link_kb,
)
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
                text=f"{prod.title} — {int(prod.price_irr):,} تومان",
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
        product_id=product.id,
        final_price_irr=str(product.price_irr),
        final_price_usdt=str(product.price_usdt or 0),
    )

    text = (
        f"📦 <b>{product.title}</b>\n\n"
        f"📝 <b>توضیحات:</b>\n{product.description or 'توضیحاتی ثبت نشده است.'}\n\n"
        f"💰 <b>قیمت:</b> {int(product.price_irr):,} تومان\n\n"
        f"لطفاً روش پرداخت یا اعمال کد تخفیف را انتخاب کنید:"
    )

    await callback.message.edit_text(
        text,
        parse_mode="HTML",
        reply_markup=get_payment_method_kb(product.id),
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

USDT_TRC20_ADDRESS = getattr(settings, "TRON_WALLET_ADDRESS", "")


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
    data = await state.get_data()

    irr_raw = data.get("final_price_irr")
    usdt_raw = data.get("final_price_usdt")

    price_irr = (
        Decimal(str(irr_raw)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if irr_raw is not None
        else Decimal(str(product.price_irr)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )

    price_usdt = (
        Decimal(str(usdt_raw)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if usdt_raw is not None
        else Decimal(str(product.price_usdt or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )

    return price_irr, price_usdt


async def _consume_discount_atomic(
        discount_id: int,
        session: AsyncSession,
) -> bool:
    """Atomically increment the usage counter on the discount code."""
    lock_stmt = (
        select(DiscountCode)
        .where(DiscountCode.id == discount_id)
        .with_for_update()
    )
    result = await session.execute(lock_stmt)
    discount: DiscountCode | None = result.scalar_one_or_none()

    if discount is None or not discount.is_active:
        logger.warning("_consume_discount_atomic: discount id=%s not found", discount_id)
        return False

    if discount.expires_at and discount.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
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
    """Persist a PENDING Invoice and Order in the same transaction."""
    if not product or not product.id:
        raise ValueError("Critical Error: Product ID is missing. Cannot create invoice.")

    if payment_method == PaymentMethod.CRYPTO:
        calc_amount_usdt = amount_usdt if amount_usdt is not None else amount
        calc_amount_irr = amount_irr if amount_irr is not None else None
    else:
        calc_amount_irr = amount_irr if amount_irr is not None else amount
        calc_amount_usdt = amount_usdt if amount_usdt is not None else None

    invoice = Invoice(
        telegram_id=telegram_id,
        amount=amount,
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
        unit_price=amount,
        total_price=amount,
        user_id=user.id if user else None,
        product_id=product.id,
        invoice_id=invoice.id,
    )
    session.add(order)
    await session.flush()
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

    if state_product_id != callback_product_id:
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

    if user is None:
        await callback.answer("لطفاً ابتدا /start را ارسال کنید.", show_alert=True)
        return

    if discount_id:
        consumed = await _consume_discount_atomic(discount_id, session)
        if not consumed:
            await callback.message.edit_text(
                "❌ ظرفیت کد تخفیف در این لحظه تکمیل شده است.\n"
                "لطفاً بدون کد تخفیف ادامه دهید یا کد دیگری وارد کنید.",
                reply_markup=get_payment_method_kb(callback_product_id),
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

    invoice.tx_hash = url_or_msg.rsplit("/", 1)[-1]
    await session.commit()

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

    if state_product_id != callback_product_id:
        await callback.answer("❌ این فاکتور منقضی شده است. لطفاً دوباره تلاش کنید.", show_alert=True)
        await state.clear()
        await callback.message.delete()
        return

    product = await _resolve_product(callback_product_id, session)
    if not product:
        await callback.answer("❌ محصول یافت نشد یا غیرفعال است", show_alert=True)
        await state.clear()
        return

    price_irr, price_usdt = await _get_fsm_prices(state, product)
    if not USDT_TRC20_ADDRESS or price_usdt <= 0:
        await callback.answer("پرداخت تتری برای این محصول فعال نیست.", show_alert=True)
        return
    discount_id: int | None = data.get("applied_discount_id")
    user = await _resolve_user(callback.from_user.id, session)

    if user is None:
        await callback.answer("لطفاً ابتدا /start را ارسال کنید.", show_alert=True)
        return

    if discount_id:
        consumed = await _consume_discount_atomic(discount_id, session)
        if not consumed:
            await callback.message.edit_text(
                "❌ ظرفیت کد تخفیف در این لحظه تکمیل شده است.\n"
                "لطفاً بدون کد تخفیف ادامه دهید.",
                reply_markup=get_payment_method_kb(callback_product_id),
            )
            await callback.answer()
            return

    try:
        # Serialize amount assignment for this shared receiving wallet.
        if session.get_bind().dialect.name == "postgresql":
            await session.execute(select(func.pg_advisory_xact_lock(9523184)))
        else:
            # SQLite serializes writes at the database level.
            await session.execute(update(Product).where(Product.id == product.id).values(id=Product.id))
        recent = await session.scalars(select(Invoice.amount_usdt).where(
            Invoice.deposit_address == USDT_TRC20_ADDRESS,
            Invoice.created_at >= datetime.now(timezone.utc) - timedelta(minutes=90),
            Invoice.amount_usdt.between(price_usdt, price_usdt + Decimal(".0099")),
        ))
        used = set(recent)
        payable = next((price_usdt + Decimal(i) / 10000 for i in range(1, 100)
                        if price_usdt + Decimal(i) / 10000 not in used), None)
        if payable is None:
            await session.rollback()
            await callback.answer("ظرفیت پرداخت تکمیل است. لطفاً بعداً تلاش کنید.", show_alert=True)
            return
        price_usdt = payable
        invoice = await _create_pending_invoice(
            user=user,
            telegram_id=callback.from_user.id,
            product=product,
            amount_irr=price_irr,
            amount=price_usdt,
            payment_method=PaymentMethod.CRYPTO,
            discount_id=discount_id,
            session=session,
        )
        invoice.deposit_address = USDT_TRC20_ADDRESS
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
    await state.set_state(None)

    text = (
        f"🪙 <b>پرداخت با تتر (TRC-20)</b>\n\n"
        f"📦 <b>محصول:</b> {product.title}\n"
        f"💵 <b>مبلغ قابل پرداخت:</b> {price_usdt} USDT\n\n"
        f"🔗 <b>آدرس کیف پول (TRC-20):</b>\n"
        f"<code>{USDT_TRC20_ADDRESS}</code>\n\n"
        f"⏳ تا ۴۵ دقیقه دقیقاً همین مبلغ را ارسال کنید؛ چهار رقم اعشار برای شناسایی فاکتور ضروری است.\n"
        f"⚠️ فقط شبکه <b>TRON (TRC-20)</b> را انتخاب کنید.\n"
        f"پرداخت به‌صورت خودکار بررسی می‌شود."
    )
    await callback.message.edit_text(
        text,
        reply_markup=get_confirm_payment_kb(invoice.id, "usdt"),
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

    if (await state.get_data()).get("product_id") != callback_product_id:
        await callback.answer("لطفاً محصول را دوباره انتخاب کنید.", show_alert=True)
        return

    product = await _resolve_product(callback_product_id, session)
    if not product:
        await callback.answer("❌ محصول یافت نشد یا غیرفعال است", show_alert=True)
        await state.clear()
        return

    stmt = (
        select(User)
        .where(User.telegram_id == callback.from_user.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    user = (await session.execute(stmt)).scalar_one_or_none()

    if not user:
        await callback.answer("❌ حساب کاربری شما یافت نشد. لطفاً دوباره /start بزنید.", show_alert=True)
        return

    price_irr, _ = await _get_fsm_prices(state, product)
    wallet_balance = Decimal(str(user.wallet_balance))

    if wallet_balance < price_irr:
        shortage = price_irr - wallet_balance
        await callback.message.edit_text(
            f"👛 <b>موجودی کیف پول ناکافی</b>\n\n"
            f"موجودی فعلی: <b>{int(wallet_balance):,} تومان</b>\n"
            f"مبلغ مورد نیاز: <b>{int(price_irr):,} تومان</b>\n"
            f"کسری: <b>{int(shortage):,} تومان</b>\n\n"
            f"لطفاً روش پرداخت دیگری انتخاب کنید:",
            reply_markup=get_payment_method_kb(callback_product_id),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    data = await state.get_data()
    discount_id: int | None = data.get("applied_discount_id")

    if discount_id:
        consumed = await _consume_discount_atomic(discount_id, session)
        if not consumed:
            await callback.message.edit_text(
                "❌ ظرفیت کد تخفیف تکمیل شده است.",
                reply_markup=get_payment_method_kb(callback_product_id),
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

        invoice.tx_hash = f"wallet:{callback.from_user.id}:{callback.message.message_id}"
        user.wallet_balance -= price_irr
        keys = await settle_invoice(session, invoice)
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
    await notify_delivery(session, invoice.id, lambda text: callback.message.answer(
        text, parse_mode="HTML", reply_markup=get_main_menu()))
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
    """User sends the USDT transaction hash."""
    if not message.from_user:
        return

    tx_hash = (message.text or "").strip()
    if not tx_hash:
        await message.answer("❌ لطفاً هش تراکنش را ارسال کنید.")
        return

    clean_hash = tx_hash.lower().removeprefix("0x")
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

    invoice = await session.get(Invoice, invoice_id, with_for_update=True)
    if not invoice or invoice.telegram_id != message.from_user.id or invoice.payment_method != PaymentMethod.CRYPTO or invoice.status != InvoiceStatus.PENDING:
        await state.clear()
        await message.answer(
            "❌ فاکتور یافت نشد یا قبلاً پردازش شده است.",
            reply_markup=get_main_menu(),
        )
        return

    await state.clear()
    await message.answer(
        f"فاکتور {invoice.id} در انتظار تأیید خودکار شبکه است. هش ارسالی را برای پیگیری نزد خود نگه دارید.",
        reply_markup=get_main_menu(),
    )


# ---------------------------------------------------------------------------
# Confirm payment callback
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("confirm_payment:"))
async def handle_confirm_payment_tap(
        callback: CallbackQuery,
        state: FSMContext,
) -> None:
    """The user tapped 'I paid' on the payment instructions message."""
    if not callback.message:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("❌ داده نامعتبر", show_alert=True)
        return

    method = parts[2]

    if method == "usdt" and str((await state.get_data()).get("pending_invoice_id")) == parts[1]:
        prompt = "📋 لطفاً <b>هش تراکنش (TxID)</b> را از کیف پول خود کپی و ارسال کنید:"
        await state.set_state(PaymentState.awaiting_usdt_tx)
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
    """User cancelled an in-progress payment."""
    if not callback.message or not callback.from_user:
        await callback.answer()
        return

    try:
        invoice_id = int((callback.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه فاکتور نامعتبر است", show_alert=True)
        return

    invoice = await session.get(Invoice, invoice_id, with_for_update=True)
    if not invoice or invoice.telegram_id != callback.from_user.id:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return
    await state.clear()
    await callback.answer("صفحه پرداخت بسته شد. پرداخت انجام‌شده همچنان بررسی می‌شود.", show_alert=True)
    await callback.message.delete()


# ---------------------------------------------------------------------------
# Global payment cancellation
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "cancel_payment")
async def handle_cancel_payment(
        callback: CallbackQuery,
        state: FSMContext,
) -> None:
    """Generic cancel pressed before an invoice was created."""
    await state.clear()

    if callback.message:
        await callback.message.edit_text("❌ فرآیند پرداخت لغو شد.")
        await callback.message.answer(
            "هر زمان آماده بودید می‌توانید مجدداً اقدام به خرید کنید.",
            reply_markup=get_main_menu(),
        )
    await callback.answer()