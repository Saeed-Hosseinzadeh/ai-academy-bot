from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.inline import get_payment_gateways_kb
from bot.keyboards.reply import get_main_menu
from core.config import config
from database.models import Invoice, InvoiceStatus, PaymentMethod, Product, User
from services.zibal_api import create_zibal_payment

logger = logging.getLogger(__name__)
router = Router()


class PaymentState(StatesGroup):
    selecting_gateway = State()
    awaiting_payment = State()


async def _safe_commit(session: AsyncSession) -> bool:
    try:
        await session.commit()
        return True
    except Exception:
        await session.rollback()
        logger.exception("Database commit failed in payment_handlers")
        return False


@router.callback_query(F.data.startswith("buy_"))
async def process_buy_product(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    await state.clear()

    if not callback.data or not callback.message:
        await callback.answer("درخواست نامعتبر است.", show_alert=True)
        return

    try:
        product_id = int(callback.data.split("_")[1])
    except (IndexError, ValueError):
        await callback.answer("شناسه محصول نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(
        select(Product).where(Product.id == product_id, Product.is_active.is_(True))
    )
    if not product:
        await callback.answer("محصول مورد نظر یافت نشد یا غیرفعال است.", show_alert=True)
        return

    await state.update_data(product_id=product.id)
    await state.set_state(PaymentState.selecting_gateway)

    price_toman = product.price_irr // 10

    await callback.message.edit_text(
        f"📦 <b>{product.name}</b>\n\n"
        f"💰 قیمت: {price_toman:,} تومان ({product.price_usdt} USDT)\n\n"
        f"لطفاً روش پرداخت مورد نظر خود را انتخاب کنید:",
        parse_mode="HTML",
        reply_markup=get_payment_gateways_kb(product.id),
    )
    await callback.answer()


@router.callback_query(PaymentState.selecting_gateway, F.data.startswith("pay_"))
async def process_gateway_selection(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if not callback.data or not callback.message or not callback.from_user:
        await callback.answer("درخواست نامعتبر است.", show_alert=True)
        return

    data_parts = callback.data.split("_")
    if len(data_parts) < 3:
        await callback.answer("اطلاعات درگاه نامعتبر است.", show_alert=True)
        return

    gateway = data_parts[1]
    try:
        product_id = int(data_parts[2])
    except ValueError:
        await callback.answer("شناسه محصول نامعتبر است.", show_alert=True)
        return

    fsm_data = await state.get_data()
    if fsm_data.get("product_id") != product_id:
        await state.clear()
        await callback.answer(
            "جلسه پرداخت منقضی شده است. لطفاً دوباره تلاش کنید.", show_alert=True
        )
        return

    user = await session.scalar(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    if not user:
        await callback.answer(
            "حساب کاربری یافت نشد. لطفاً /start را بزنید.", show_alert=True
        )
        return

    product = await session.scalar(
        select(Product).where(Product.id == product_id, Product.is_active.is_(True))
    )
    if not product:
        await callback.answer("محصول ناموجود یا غیرفعال است.", show_alert=True)
        return

    # ۱. لغو فاکتورهای معلق قبلی کاربر برای جلوگیری از ایجاد فاکتورهای تکراری
    await session.execute(
        update(Invoice)
        .where(
            Invoice.telegram_id == user.telegram_id,
            Invoice.status == InvoiceStatus.PENDING.value,
        )
        .values(status=InvoiceStatus.CANCELLED.value)
    )

    # ۲. ایجاد فاکتور جدید
    new_invoice = Invoice(
        telegram_id=user.telegram_id,
        product_id=product.id,
        amount_irr=product.price_irr,
        amount_usdt=product.price_usdt,
        payment_method=gateway,
        status=InvoiceStatus.PENDING.value,
    )
    session.add(new_invoice)
    if not await _safe_commit(session):
        await callback.answer(
            "خطا در ثبت فاکتور. لطفاً مجدداً تلاش کنید.", show_alert=True
        )
        return

    if gateway == PaymentMethod.ZIBAL.value:
        amount_toman = product.price_irr // 10
        payment_url, authority = await create_zibal_payment(
            merchant=config.ZIBAL_MERCHANT,
            amount=amount_toman,
            callback_url=config.ZIBAL_CALLBACK_URL,
            order_id=new_invoice.id,
            description=f"خرید {product.name} توسط کاربر {user.telegram_id}",
        )

        if not authority and not payment_url:
            new_invoice.status = InvoiceStatus.FAILED.value
            await _safe_commit(session)
            await callback.message.edit_text(
                "❌ خطا در اتصال به درگاه زیبال. لطفاً بعداً تلاش کنید."
            )
            await state.clear()
            return

        raw_val = str(authority or payment_url).strip().rstrip("/")
        track_id = raw_val.split("/")[-1]
        start_url = f"https://gateway.zibal.ir/start/{track_id}"

        new_invoice.authority = str(track_id)
        await _safe_commit(session)

        await state.update_data(invoice_id=new_invoice.id)
        await state.set_state(PaymentState.awaiting_payment)

        pay_kb = InlineKeyboardBuilder()
        pay_kb.button(text="💳 ورود به درگاه پرداخت زیبال", url=start_url)
        pay_kb.button(text="❌ انصراف", callback_data="cancel_payment")
        pay_kb.adjust(1)

        await callback.message.edit_text(
            f"🔗 <b>فاکتور پرداخت زیبال صادر شد:</b>\n\n"
            f"مبلغ: <b>{amount_toman:,} تومان</b>\n"
            f"شماره فاکتور: <code>#{new_invoice.id}</code>\n\n"
            f"جهت تکمیل خرید روی دکمه زیر کلیک کنید:",
            parse_mode="HTML",
            reply_markup=pay_kb.as_markup(),
        )

    elif gateway in (PaymentMethod.USDT.value, "tron"):
        await state.update_data(invoice_id=new_invoice.id)
        await state.set_state(PaymentState.awaiting_payment)

        tron_address = getattr(
            config,
            "TRON_WALLET_ADDRESS",
            getattr(config, "TRON_DEPOSIT_ADDRESS", ""),
        )

        pay_kb = InlineKeyboardBuilder()
        pay_kb.button(text="❌ انصراف", callback_data="cancel_payment")

        await callback.message.edit_text(
            f"🌐 <b>پرداخت ارز دیجیتال (TRC-20 USDT):</b>\n\n"
            f"شماره فاکتور: <code>#{new_invoice.id}</code>\n"
            f"مبلغ قابل پرداخت: <b>{product.price_usdt} USDT</b>\n\n"
            f"لطفاً دقیقاً مبلغ فوق را به آدرس زیر واریز کنید:\n"
            f"<code>{tron_address}</code>\n\n"
            f"⚡ پس از تراکنش، شبکه ترون به‌صورت خودکار واریزی را تایید کرده و لایسنس تحویل داده می‌شود.",
            parse_mode="HTML",
            reply_markup=pay_kb.as_markup(),
        )

    await callback.answer()


@router.callback_query(F.data == "cancel_payment")
async def cancel_payment_callback(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    invoice_id = data.get("invoice_id")
    if invoice_id:
        await session.execute(
            update(Invoice)
            .where(
                Invoice.id == invoice_id,
                Invoice.status == InvoiceStatus.PENDING.value,
            )
            .values(status=InvoiceStatus.CANCELLED.value)
        )
        await _safe_commit(session)

    await state.clear()
    if callback.message:
        await callback.message.edit_text("❌ فرآیند خرید لغو شد.")
    await callback.answer("خرید لغو شد.")


@router.message(PaymentState.awaiting_payment, F.text.in_({"لغو", "❌ لغو", "/cancel"}))
async def cancel_payment_flow(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    invoice_id = data.get("invoice_id")
    if invoice_id:
        await session.execute(
            update(Invoice)
            .where(
                Invoice.id == invoice_id,
                Invoice.status == InvoiceStatus.PENDING.value,
            )
            .values(status=InvoiceStatus.CANCELLED.value)
        )
        await _safe_commit(session)

    await state.clear()
    await message.answer(
        "فرآیند پرداخت لغو شد.",
        reply_markup=get_main_menu(),
    )


# ۳. مدیریت تمام پیام‌های غیرمنتظره کاربر در حالت انتظار پرداخت
@router.message(PaymentState.awaiting_payment)
async def process_unexpected_payment_input(message: Message) -> None:
    await message.answer(
        "⚠️ <b>شما یک پرداخت فعال در جریان دارید.</b>\n\n"
        "لطفاً جهت تکمیل خرید، از طریق دکمه‌های پیام فاکتور اقدام کنید.\n"
        "در صورتی که می‌خواهید فرآیند خرید را متوقف کنید، کلمه <b>«لغو»</b> را ارسال کنید یا روی دکمه <b>«❌ انصراف»</b> بزنید.",
        parse_mode="HTML",
    )