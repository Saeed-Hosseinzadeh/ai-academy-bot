# bot/handlers/payment_handlers.py

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.payment_kb import (
    get_invoice_actions_kb,
    get_payment_methods_kb,
    get_usdt_payment_kb,
    get_zibal_pay_kb,
)
from bot.states.user_states import LicensePurchase
from core.config import config
from models import Invoice, InvoiceStatus, PaymentMethod, Product, User
from services.tron_worker import TronWorker
from services.zibal_api import ZibalService

router = Router()


def _quantize_usdt(value: Decimal | float | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _format_usdt(value: Decimal | float | str) -> str:
    return f"{_quantize_usdt(value):f}"


def _build_invoice_preview(product: Product, invoice: Invoice) -> str:
    status_str = invoice.status.value if hasattr(invoice.status, "value") else str(invoice.status)
    return (
        "🧾 <b>پیش‌فاکتور شما</b>\n\n"
        f"📦 <b>محصول:</b> {product.name}\n"
        f"💵 <b>مبلغ ریالی:</b> {invoice.amount_irr:,} تومان\n"
        f"💎 <b>مبلغ تتری:</b> {_format_usdt(invoice.amount_usdt)} USDT\n"
        f"🆔 <b>شماره فاکتور:</b> {invoice.id}\n"
        f"📌 <b>وضعیت:</b> {status_str}\n\n"
        "لطفاً روش پرداخت را انتخاب کنید:"
    )


async def _notify_admins(bot: Any, text: str) -> None:
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(chat_id=admin_id, text=text)
        except Exception:
            continue


async def _get_invoice_with_product(
    session: AsyncSession,
    invoice_id: int,
    telegram_id: int,
    for_update: bool = False,
) -> tuple[Invoice | None, Product | None]:
    stmt: Select[tuple[Invoice, Product]] = (
        select(Invoice, Product)
        .join(Product, Product.id == Invoice.product_id)
        .where(Invoice.id == invoice_id, Invoice.telegram_id == telegram_id)
    )
    if for_update:
        stmt = stmt.with_for_update()

    result = await session.execute(stmt)
    row = result.first()
    if row is None:
        return None, None
    return row[0], row[1]


async def _mark_invoice_paid(
    session: AsyncSession,
    invoice: Invoice,
) -> None:
    invoice.status = InvoiceStatus.PAID.value
    await session.commit()
    await session.refresh(invoice)


async def _is_txid_already_used(session: AsyncSession, txid: str) -> bool:
    """بررسی اینکه آیا این TXID قبلاً در دیتابیس ثبت شده است یا خیر."""
    existing = await session.scalar(
        select(Invoice).where(Invoice.txid == txid)
    )
    return existing is not None


@router.callback_query(F.data.startswith("buy_prod:"))
async def create_invoice_for_product(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        product_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("داده نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(
        select(Product).where(Product.id == product_id, Product.is_active.is_(True))
    )
    if product is None:
        await callback.answer("محصول مورد نظر یافت نشد یا غیرفعال است.", show_alert=True)
        return

    user = await session.scalar(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    if user is None:
        await callback.answer("ابتدا /start را ارسال کنید.", show_alert=True)
        return

    invoice = Invoice(
        telegram_id=callback.from_user.id,
        product_id=product.id,
        amount_irr=product.price_irr,
        amount_usdt=_quantize_usdt(product.price_usdt),
        status=InvoiceStatus.PENDING.value,
    )
    session.add(invoice)
    await session.commit()
    await session.refresh(invoice)

    await state.set_state(LicensePurchase.select_payment_method)
    await state.update_data(invoice_id=invoice.id, product_id=product.id)

    await callback.message.answer(
        _build_invoice_preview(product, invoice),
        reply_markup=get_payment_methods_kb(invoice.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("invoice_pay:"))
async def show_invoice_payment_methods(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=callback.from_user.id,
    )
    if invoice is None or product is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    if invoice.status != InvoiceStatus.PENDING.value:
        await callback.answer("این فاکتور دیگر قابل پرداخت نیست.", show_alert=True)
        return

    await state.set_state(LicensePurchase.select_payment_method)
    await state.update_data(invoice_id=invoice.id, product_id=product.id)

    await callback.message.edit_text(
        _build_invoice_preview(product, invoice),
        reply_markup=get_payment_methods_kb(invoice.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pay_method:zibal:"))
async def start_zibal_payment(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[2])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=callback.from_user.id,
    )
    if invoice is None or product is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    if invoice.status != InvoiceStatus.PENDING.value:
        await callback.answer("این فاکتور دیگر قابل پرداخت نیست.", show_alert=True)
        return

    zibal = ZibalService(merchant=config.ZIBAL_MERCHANT)
    callback_url = "https://example.com/payment/zibal/callback"
    description = f"Invoice #{invoice.id} | Product: {product.name}"

    try:
        zibal_result = await zibal.request_payment(
            amount_irr=invoice.amount_irr,
            description=description,
            callback_url=callback_url,
        )
    except Exception:
        await callback.answer("خطا در ایجاد لینک پرداخت زیبال.", show_alert=True)
        return

    invoice.payment_method = PaymentMethod.ZIBAL.value
    invoice.authority = zibal_result["track_id"]
    await session.commit()

    text = (
        "💳 <b>پرداخت ریالی زیبال</b>\n\n"
        f"🆔 <b>شماره فاکتور:</b> {invoice.id}\n"
        f"💵 <b>مبلغ:</b> {invoice.amount_irr:,} تومان\n\n"
        "برای تکمیل پرداخت روی دکمه زیر بزنید. "
        "پس از پرداخت، گزینه بررسی وضعیت را انتخاب کنید."
    )

    await callback.message.edit_text(
        text,
        reply_markup=get_zibal_pay_kb(
            payment_url=zibal_result["payment_url"],
            invoice_id=invoice.id,
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("check_zibal:"))
async def check_zibal_payment(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=callback.from_user.id,
        for_update=True,
    )
    if invoice is None or product is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    if invoice.status == InvoiceStatus.PAID.value:
        await callback.answer("این فاکتور قبلاً پرداخت شده است.", show_alert=True)
        return

    if not invoice.authority:
        await callback.answer("اطلاعات پرداخت زیبال برای این فاکتور ثبت نشده است.", show_alert=True)
        return

    zibal = ZibalService(merchant=config.ZIBAL_MERCHANT)

    try:
        verify_result = await zibal.verify_payment(track_id=invoice.authority)
    except Exception:
        await callback.answer("خطا در استعلام وضعیت پرداخت.", show_alert=True)
        return

    if verify_result.get("success"):
        await _mark_invoice_paid(session, invoice)

        success_text = (
            "✅ <b>پرداخت شما با موفقیت تایید شد.</b>\n\n"
            f"🧾 شماره فاکتور: {invoice.id}\n"
            f"📦 محصول: {product.name}\n"
            f"💳 روش پرداخت: زیبال"
        )
        await callback.message.edit_text(success_text)
        await _notify_admins(
            callback.bot,
            (
                "✅ پرداخت جدید تایید شد\n"
                f"User: {callback.from_user.id}\n"
                f"Invoice: {invoice.id}\n"
                f"Product: {product.name}\n"
                f"Method: Zibal"
            ),
        )
    else:
        await callback.answer("پرداخت هنوز تایید نشده یا ناموفق بوده است.", show_alert=True)


@router.callback_query(F.data.startswith("pay_method:usdt:"))
async def start_usdt_payment(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[2])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=callback.from_user.id,
    )
    if invoice is None or product is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    if invoice.status != InvoiceStatus.PENDING.value:
        await callback.answer("این فاکتور دیگر قابل پرداخت نیست.", show_alert=True)
        return

    invoice.payment_method = PaymentMethod.USDT.value
    await session.commit()

    await state.update_data(awaiting_txid_invoice_id=invoice.id)

    text = (
        "💎 <b>پرداخت USDT-TRC20</b>\n\n"
        f"🆔 <b>شماره فاکتور:</b> {invoice.id}\n"
        f"📦 <b>محصول:</b> {product.name}\n"
        f"💰 <b>مبلغ:</b> {_format_usdt(invoice.amount_usdt)} USDT\n"
        f"🏦 <b>آدرس ولت مقصد:</b>\n<code>{config.TRON_WALLET_ADDRESS}</code>\n\n"
        "پس از واریز، می‌توانید TXID را ارسال کنید یا از گزینه بررسی خودکار استفاده نمایید."
    )

    await callback.message.edit_text(
        text,
        reply_markup=get_usdt_payment_kb(invoice.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("submit_txid:"))
async def request_txid_from_user(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice = await session.scalar(
        select(Invoice).where(
            Invoice.id == invoice_id,
            Invoice.telegram_id == callback.from_user.id,
        )
    )
    if invoice is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    # تنظیم State اختصاصی برای دریافت TXID
    await state.set_state(LicensePurchase.awaiting_txid)
    await state.update_data(awaiting_txid_invoice_id=invoice_id)

    await callback.message.answer("لطفاً TXID تراکنش TRC20 خود را ارسال کنید:")
    await callback.answer()


# افزودن فیلتر State اختصاصی جهت جلوگیری از تداخل با پیام‌های دیگر
@router.message(LicensePurchase.awaiting_txid, F.text.regexp(r"^[a-fA-F0-9]{32,128}$"))
async def handle_submitted_txid(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.text is None:
        return

    data = await state.get_data()
    invoice_id = data.get("awaiting_txid_invoice_id")
    if not invoice_id:
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=int(invoice_id),
        telegram_id=message.from_user.id,
        for_update=True,
    )
    if invoice is None or product is None:
        await message.answer("فاکتور مرتبط یافت نشد.")
        await state.clear()
        return

    if invoice.status == InvoiceStatus.PAID.value:
        await message.answer("این فاکتور قبلاً پرداخت شده است.")
        await state.clear()
        return

    submitted_txid = message.text.strip()

    # بررسی عدم استفاده قبلی از این TXID
    if await _is_txid_already_used(session, submitted_txid):
        await message.answer("این TXID قبلاً در سیستم ثبت شده است.")
        return

    tron_worker = TronWorker()
    try:
        transfers = await tron_worker.check_address_transfers(
            min_amount_usdt=float(_quantize_usdt(invoice.amount_usdt))
        )
    except Exception:
        invoice.txid = submitted_txid
        await session.commit()
        await message.answer("TXID شما ثبت شد و توسط ادمین بررسی خواهد شد.")
        await _notify_admins(
            message.bot,
            (
                "🟡 TXID جدید برای بررسی ثبت شد\n"
                f"User: {message.from_user.id}\n"
                f"Invoice: {invoice.id}\n"
                f"TXID: {submitted_txid}"
            ),
        )
        await state.clear()
        return

    # تطبیق TXID ارسال شده با شبکه‌ ترون و چک عدم تکرار TXID
    matched_transfer = next(
        (
            tx for tx in transfers
            if tx.get("txid") == submitted_txid
            and _quantize_usdt(tx.get("amount_usdt", 0)) == _quantize_usdt(invoice.amount_usdt)
            and tx.get("to_address") == config.TRON_WALLET_ADDRESS
        ),
        None,
    )

    invoice.txid = submitted_txid

    if matched_transfer is None:
        await session.commit()
        await message.answer(
            "TXID ثبت شد اما تطبیق خودکار انجام نشد. درخواست شما برای بررسی ادمین ارسال شد."
        )
        await _notify_admins(
            message.bot,
            (
                "🟡 پرداخت USDT نیازمند بررسی ادمین\n"
                f"User: {message.from_user.id}\n"
                f"Invoice: {invoice.id}\n"
                f"Product: {product.name}\n"
                f"Amount: {_format_usdt(invoice.amount_usdt)} USDT\n"
                f"TXID: {submitted_txid}"
            ),
        )
        await state.clear()
        return

    await _mark_invoice_paid(session, invoice)

    await message.answer(
        "✅ پرداخت تتری شما با موفقیت تایید شد.\n\n"
        f"🧾 شماره فاکتور: {invoice.id}\n"
        f"📦 محصول: {product.name}\n"
        f"💎 مبلغ: {_format_usdt(invoice.amount_usdt)} USDT"
    )
    await _notify_admins(
        message.bot,
        (
            "✅ پرداخت USDT تایید شد\n"
            f"User: {message.from_user.id}\n"
            f"Invoice: {invoice.id}\n"
            f"Product: {product.name}\n"
            f"Amount: {_format_usdt(invoice.amount_usdt)} USDT\n"
            f"TXID: {submitted_txid}"
        ),
    )
    await state.clear()


@router.callback_query(F.data.startswith("check_usdt:"))
async def auto_check_usdt_payment(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=callback.from_user.id,
        for_update=True,
    )
    if invoice is None or product is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    if invoice.status == InvoiceStatus.PAID.value:
        await callback.answer("این فاکتور قبلاً پرداخت شده است.", show_alert=True)
        return

    tron_worker = TronWorker()

    try:
        transfers = await tron_worker.check_address_transfers(
            min_amount_usdt=float(_quantize_usdt(invoice.amount_usdt))
        )
    except Exception:
        await callback.answer("خطا در استعلام شبکه ترون.", show_alert=True)
        return

    # استخراج تمام TXIDهایی که در سیستم ما قبلاً استفاده شده‌اند
    used_txids_stmt = select(Invoice.txid).where(Invoice.txid.is_not(None))
    used_txids_res = await session.scalars(used_txids_stmt)
    used_txids = set(used_txids_res.all())

    # یافتن تراکنشی که مبلغ و ولت مقصدش یکسان است و TXID آن قبلا استفاده نشده
    matched_transfer = next(
        (
            tx for tx in transfers
            if _quantize_usdt(tx.get("amount_usdt", 0)) == _quantize_usdt(invoice.amount_usdt)
            and tx.get("to_address") == config.TRON_WALLET_ADDRESS
            and tx.get("txid") not in used_txids
            and (invoice.txid is None or tx.get("txid") == invoice.txid)
        ),
        None,
    )

    if matched_transfer is None:
        await callback.answer("تراکنش منطبق و معتبری یافت نشد.", show_alert=True)
        return

    invoice.txid = str(matched_transfer["txid"])
    await _mark_invoice_paid(session, invoice)

    await callback.message.edit_text(
        "✅ پرداخت USDT شما با موفقیت تایید شد.\n\n"
        f"🧾 شماره فاکتور: {invoice.id}\n"
        f"📦 محصول: {product.name}\n"
        f"💎 مبلغ: {_format_usdt(invoice.amount_usdt)} USDT\n"
        f"🔗 TXID: <code>{invoice.txid}</code>"
    )
    await _notify_admins(
        callback.bot,
        (
            "✅ پرداخت USDT تایید شد\n"
            f"User: {callback.from_user.id}\n"
            f"Invoice: {invoice.id}\n"
            f"Product: {product.name}\n"
            f"Amount: {_format_usdt(invoice.amount_usdt)} USDT\n"
            f"TXID: {invoice.txid}"
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pay_cancel:"))
async def cancel_invoice_payment(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer("کاربر نامعتبر است.", show_alert=True)
        return

    try:
        invoice_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("شناسه فاکتور نامعتبر است.", show_alert=True)
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=callback.from_user.id,
    )
    if invoice is None:
        await callback.answer("فاکتور یافت نشد.", show_alert=True)
        return

    if invoice.status == InvoiceStatus.PAID.value:
        await callback.answer("فاکتور پرداخت‌شده قابل لغو نیست.", show_alert=True)
        return

    invoice.status = InvoiceStatus.FAILED.value
    await session.commit()
    await state.clear()  # پاکسازی وضعیت FSM

    text = "❌ فاکتور شما لغو شد."
    if product is not None:
        text += f"\n\n📦 محصول: {product.name}\n🆔 شماره فاکتور: {invoice.id}"

    await callback.message.edit_text(text)
    await callback.answer()


# اصلاح فیلتر دیپ‌لینک برای جلوگیری از بلعیدن دستورات استارت معمولی
@router.message(CommandStart(deep_link=True), F.command.args.startswith("invoice_"))
async def handle_start_with_invoice_hint(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
) -> None:
    if message.from_user is None or command.args is None:
        return

    try:
        invoice_id = int(command.args.split("_", 1)[1])
    except (IndexError, ValueError):
        return

    invoice, product = await _get_invoice_with_product(
        session=session,
        invoice_id=invoice_id,
        telegram_id=message.from_user.id,
    )
    if invoice is None or product is None:
        await message.answer("فاکتور مورد نظر یافت نشد.")
        return

    await message.answer(
        _build_invoice_preview(product, invoice),
        reply_markup=get_invoice_actions_kb(invoice.id),
    )