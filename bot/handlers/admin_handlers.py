from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aiogram import Bot, F, Router, html
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.admin_filter import IsAdmin
from bot.keyboards.admin_kb import (
    get_admin_leads_kb,
    get_admin_main_kb,
    get_admin_products_kb,
    get_cancel_kb,
    get_lead_action_kb,
    get_licenses_select_product_kb,
    get_product_manage_kb,
)
from bot.states.admin import (
    AddLicenseSG,
    AddProductSG,
    EditProductSG,
)
from database.models import (
    ConsultationLead,
    Invoice,
    InvoiceStatus,
    PaymentMethod,
    LeadStatus,
    License,
    Product,
    User,
    WithdrawalRequest,
    WithdrawalStatus,
)

logger = logging.getLogger(__name__)

router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


# ---------------------------------------------------------------------------
# 1. Main Navigation & Cancellation
# ---------------------------------------------------------------------------

@router.message(Command("admin"))
@router.message(F.text.contains("پنل مدیریت"))
async def admin_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "👨‍💼 <b>به پنل مدیریت خوش آمدید.</b>",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"admin_main", "admin:main"}))
async def back_to_admin_main(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    await state.clear()
    await call.message.edit_text(
        "👨‍💼 <b>پنل مدیریت:</b>",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.in_({"admin_cancel", "admin:cancel"}))
async def cancel_action(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    await state.clear()
    await call.message.edit_text(
        "❌ عملیات لغو شد.",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )
    await call.answer()


# ---------------------------------------------------------------------------
# 2. System Stats
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_stats", "admin:stats"}))
async def show_stats(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    user_count = (await session.execute(select(func.count(User.id)))).scalar() or 0
    order_count = (await session.execute(select(func.count(Invoice.id)))).scalar() or 0

    irr, usdt = sales_totals()
    total_irr, total_usdt = (await session.execute(
        select(irr, usdt).where(Invoice.status == InvoiceStatus.PAID)
    )).one()
    sold_licenses = (
        await session.execute(
            select(func.count(License.id)).where(License.is_used.is_(True))
        )
    ).scalar() or 0

    available_licenses = (
        await session.execute(
            select(func.count(License.id)).where(License.is_used.is_(False))
        )
    ).scalar() or 0

    pending_withdrawals = (
        await session.execute(
            select(func.count(WithdrawalRequest.id)).where(
                WithdrawalRequest.status == WithdrawalStatus.PENDING
            )
        )
    ).scalar() or 0

    text = (
        f"📊 <b>آمار و گزارشات سیستم</b>\n\n"
        f"👥 کل کاربران: <b>{user_count:,}</b>\n"
        f"🧾 کل فاکتورها: <b>{order_count:,}</b>\n\n"
        f"🔑 لایسنس‌های فروخته‌شده: <b>{sold_licenses:,}</b>\n"
        f"🟢 لایسنس‌های موجود: <b>{available_licenses:,}</b>\n\n"
        f"⏳ درخواست‌های برداشت در انتظار تسویه: <b>{pending_withdrawals:,}</b>\n\n"
        f"💰 <b>کل درآمد تاییدشده:</b>\n"
        f"  ▫️ ریالی: <b>{total_irr:,} تومان</b>\n"
        f"  ▫️ تتری: <b>{total_usdt:,.2f} USDT</b>"
    )

    builder = InlineKeyboardBuilder()
    for days, label in REPORT_PERIODS.items():
        builder.button(text=label, callback_data=f"admin_report:{days}:0")
    builder.button(text="بازگشت", callback_data="admin_main")
    builder.adjust(3, 1)
    await call.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
    await call.answer()


REPORT_PERIODS = {1: "۲۴ ساعت اخیر", 7: "۷ روز اخیر", 30: "۳۰ روز اخیر"}


def sales_totals():
    fiat = Invoice.payment_method.in_((PaymentMethod.CARD, PaymentMethod.WALLET))
    crypto = Invoice.payment_method.in_((PaymentMethod.CRYPTO, PaymentMethod.USDT))
    return (
        func.coalesce(func.sum(func.coalesce(Invoice.amount_irr, Invoice.amount)).filter(fiat), 0),
        func.coalesce(func.sum(func.coalesce(Invoice.amount_usdt, Invoice.amount)).filter(crypto), 0),
    )


@router.callback_query(F.data.startswith("admin_report:"))
async def show_period_report(call: CallbackQuery, session: AsyncSession) -> None:
    _, raw_days, raw_page = call.data.split(":")
    days, page = int(raw_days), int(raw_page)
    if days not in REPORT_PERIODS or page < 0:
        await call.answer("بازه نامعتبر است.", show_alert=True)
        return
    since = datetime.now(timezone.utc) - timedelta(days=days)
    filters = (Invoice.status == InvoiceStatus.PAID,
               func.coalesce(Invoice.paid_at, Invoice.updated_at) >= since)
    metrics = (func.count(Invoice.id), *sales_totals())
    count, irr, usdt = (await session.execute(select(*metrics).where(*filters))).one()
    rows = (await session.execute(
        select(Product.title, *metrics).select_from(Invoice).join(Product)
        .where(*filters).group_by(Product.id, Product.title)
        .order_by(func.count(Invoice.id).desc(), Product.id).offset(page * 8).limit(9)
    )).all()
    lines = [f"فروش {REPORT_PERIODS[days]}",
             f"مجموع {count:,} خرید · {irr:,} تومان · {usdt:,} USDT"]
    for title, qty, toman, tether in rows[:8]:
        lines.append(f"{html.quote(title)} · {qty:,} خرید · {toman:,} تومان · {tether:,} USDT")
    builder = InlineKeyboardBuilder()
    if page:
        builder.button(text="قبلی", callback_data=f"admin_report:{days}:{page-1}")
    if len(rows) > 8:
        builder.button(text="بعدی", callback_data=f"admin_report:{days}:{page+1}")
    builder.button(text="بازگشت به آمار", callback_data="admin_stats")
    await call.message.edit_text("\n\n".join(lines), reply_markup=builder.as_markup(), parse_mode="HTML")
    await call.answer()

# ---------------------------------------------------------------------------
# 3. Product Management
# ---------------------------------------------------------------------------

async def _render_product_manage(call: CallbackQuery, session: AsyncSession, prod_id: int) -> None:
    if not call.message:
        return

    product = await session.scalar(select(Product).where(Product.id == prod_id))
    if not product:
        await call.message.edit_text("❌ محصول یافت نشد.", reply_markup=get_admin_main_kb(), parse_mode="HTML")
        return

    unused_licenses = (
        await session.execute(
            select(func.count(License.id)).where(
                License.product_id == prod_id, License.is_used.is_(False)
            )
        )
    ).scalar() or 0

    description_text = (
        product.description
        if product.description and product.description.strip() not in ("-", "")
        else "ثبت نشده"
    )

    price_usdt_str = f"{Decimal(str(product.price_usdt)):,.2f}" if product.price_usdt is not None else "0.00"

    text = (
        f"📦 <b>نام محصول:</b> {html.quote(product.title)}\n"
        f"📝 <b>توضیحات:</b> {html.quote(description_text)}\n"
        f"💵 <b>قیمت ریالی:</b> {int(product.price_irr):,} تومان\n"
        f"🪙 <b>قیمت تتری:</b> {price_usdt_str} USDT\n"
        f"🔘 <b>وضعیت:</b> {'🟢 فعال' if product.is_active else '🔴 غیرفعال'}\n\n"
        f"🔑 <b>موجودی لایسنس‌های آماده:</b> <code>{unused_licenses}</code> عدد"
    )

    await call.message.edit_text(
        text,
        reply_markup=get_product_manage_kb(product.id, product.is_active),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"admin_products", "admin:products"}))
async def show_admin_products(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    products = (await session.execute(select(Product).order_by(Product.id))).scalars().all()
    await call.message.edit_text(
        "📦 <b>لیست محصولات:</b>\n"
        "جهت ویرایش، فعال/غیرفعال‌سازی، حذف یا افزودن لایسنس روی محصول کلیک کنید.",
        reply_markup=get_admin_products_kb(products),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith(("prod_manage:", "admin:product:view:")))
async def manage_product(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    await _render_product_manage(call, session, prod_id)
    await call.answer()


@router.callback_query(F.data.startswith("prod_toggle:"))
async def toggle_product_status(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    product.is_active = not product.is_active
    await session.commit()
    await call.answer(
        f"وضعیت محصول به {'فعال 🟢' if product.is_active else 'غیرفعال 🔴'} تغییر کرد.",
        show_alert=False,
    )
    await _render_product_manage(call, session, prod_id)


# --- Edit Product Details ---

@router.callback_query(F.data.startswith("prod_edit_name:"))
async def start_edit_name(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.title)
    await call.message.edit_text(
        "✏️ لطفاً <b>نام جدید محصول</b> را وارد کنید:",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(EditProductSG.title)
async def process_edit_name(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if not message.text or not message.text.strip():
        await message.answer(
            "❌ لطفاً نام محصول را به‌صورت متنی وارد کنید:",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    prod_id = data.get("product_id")
    if not prod_id:
        await state.clear()
        await message.answer(
            "❌ نشست شما منقضی شده است. لطفاً دوباره تلاش کنید.",
            reply_markup=get_admin_main_kb(),
            parse_mode="HTML",
        )
        return

    new_title = message.text.strip()

    await session.execute(update(Product).where(Product.id == prod_id).values(title=new_title))
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ نام محصول به <b>{html.quote(new_title)}</b> تغییر یافت.",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("prod_edit_desc:"))
async def start_edit_desc(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.description)
    await call.message.edit_text(
        "📝 لطفاً <b>توضیحات جدید محصول</b> را وارد کنید\n"
        "(برای پاک‌کردن توضیحات، کاراکتر '-' را ارسال کنید):",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(EditProductSG.description)
async def process_edit_desc(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if not message.text:
        await message.answer(
            "❌ لطفاً توضیحات متنی وارد کنید (یا '-' برای خالی‌کردن):",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    prod_id = data.get("product_id")
    if not prod_id:
        await state.clear()
        await message.answer(
            "❌ نشست شما منقضی شده است. لطفاً دوباره تلاش کنید.",
            reply_markup=get_admin_main_kb(),
            parse_mode="HTML",
        )
        return

    raw = message.text.strip()
    new_desc: str | None = None if raw == "-" else raw

    await session.execute(
        update(Product).where(Product.id == prod_id).values(description=new_desc)
    )
    await session.commit()
    await state.clear()

    await message.answer(
        "✅ توضیحات محصول با موفقیت به‌روزرسانی شد.",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("prod_edit_irr:"))
async def start_edit_irr(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.price_irr)
    await call.message.edit_text(
        "💵 لطفاً <b>قیمت جدید به تومان (ریالی)</b> را به‌صورت عدد وارد کنید:",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(EditProductSG.price_irr)
async def process_edit_irr(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = (message.text or "").strip().replace(",", "").replace("،", "")
    try:
        new_price = Decimal(raw).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if new_price < 0:
            raise ValueError()
    except Exception:
        await message.answer(
            "❌ لطفاً یک عدد معتبر وارد کنید:",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    prod_id = data.get("product_id")
    if not prod_id:
        await state.clear()
        await message.answer(
            "❌ نشست شما منقضی شده است. لطفاً دوباره تلاش کنید.",
            reply_markup=get_admin_main_kb(),
            parse_mode="HTML",
        )
        return

    await session.execute(
        update(Product).where(Product.id == prod_id).values(price_irr=int(new_price))
    )
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ قیمت ریالی محصول به <b>{int(new_price):,} تومان</b> تغییر یافت.",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("prod_edit_usdt:"))
async def start_edit_usdt(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.price_usdt)
    await call.message.edit_text(
        "🪙 لطفاً <b>قیمت جدید تتری (USDT)</b> را وارد کنید:\nمثال: 3.50",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(EditProductSG.price_usdt)
async def process_edit_usdt(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = (message.text or "").strip()
    try:
        new_price = Decimal(raw)
        if new_price < 0:
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(
            "❌ لطفاً قیمت تتری را به‌صورت عدد مثبت وارد کنید (مثال: 2.50):",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    prod_id: int = data["product_id"]

    # ✅ تغییر float(new_price) به new_price (Decimal)
    await session.execute(
        update(Product).where(Product.id == prod_id).values(price_usdt=new_price)
    )
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ قیمت تتری محصول به <b>{new_price} USDT</b> تغییر یافت.",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


# --- Delete Product ---

@router.callback_query(F.data.startswith("prod_delete_ask:"))
async def ask_delete_product(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    builder.button(
        text="⚠️ بله، حذف کامل شود",
        callback_data=f"prod_delete_confirm:{prod_id}",
    )
    builder.button(text="❌ انصراف", callback_data=f"prod_manage:{prod_id}")
    builder.adjust(1)

    await call.message.edit_text(
        f"🚨 <b>آیا از حذف کامل محصول «{html.quote(product.title)}» اطمینان دارید؟</b>\n\n"
        f"⚠️ <i>با حذف محصول، تمام لایسنس‌های مرتبط نیز پاک خواهند شد.</i>",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("prod_delete_confirm:"))
async def confirm_delete_product(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    try:
        await session.execute(delete(License).where(License.product_id == prod_id))
        await session.delete(product)
        await session.commit()
        await call.answer("✅ محصول با موفقیت حذف شد.")

        products = (await session.execute(select(Product).order_by(Product.id))).scalars().all()
        await call.message.edit_text(
            "📦 <b>لیست محصولات:</b>\n"
            "جهت ویرایش، فعال/غیرفعال‌سازی، حذف یا افزودن لایسنس روی محصول کلیک کنید.",
            reply_markup=get_admin_products_kb(products),
            parse_mode="HTML",
        )
    except Exception as exc:
        await session.rollback()
        logger.error("Failed to delete product %s: %s", prod_id, exc)
        await call.answer(
            "❌ خطا در حذف محصول. ممکن است فاکتورهای وابسته وجود داشته باشند.",
            show_alert=True,
        )


# ---------------------------------------------------------------------------
# 4. FSM: Add New Product
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"prod_add", "admin:product:add"}))
async def start_add_product(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    await state.set_state(AddProductSG.title)
    await call.message.edit_text(
        "➕ <b>افزودن محصول جدید</b>\n\nلطفاً <b>نام محصول</b> را وارد کنید:",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(AddProductSG.title)
async def process_prod_name(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.strip():
        await message.answer(
            "❌ لطفاً نام محصول را به‌صورت متنی وارد کنید:",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    await state.update_data(title=message.text.strip())
    await state.set_state(AddProductSG.description)
    await message.answer(
        "لطفاً <b>توضیحات محصول</b> را وارد کنید\n(برای رد کردن '-' ارسال کنید):",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )


@router.message(AddProductSG.description)
async def process_prod_desc(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer(
            "❌ لطفاً توضیحات متنی وارد کنید (یا '-' برای رد کردن):",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    raw = message.text.strip()
    await state.update_data(description=None if raw == "-" else raw)
    await state.set_state(AddProductSG.price_irr)
    await message.answer(
        "لطفاً <b>قیمت به تومان (ریالی)</b> را به‌صورت عدد وارد کنید:\nمثال: 150000",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )


@router.message(AddProductSG.price_irr)
async def process_prod_price_irr(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().replace(",", "").replace("،", "")
    try:
        price_irr = Decimal(raw).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if not price_irr.is_finite() or not 0 <= price_irr < Decimal("1e14"):
            raise ValueError()
    except Exception:
        await message.answer(
            "❌ لطفاً یک عدد معتبر وارد کنید:",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    await state.update_data(price_irr=int(price_irr))
    await state.set_state(AddProductSG.price_usdt)
    await message.answer(
        "لطفاً <b>قیمت تتری (USDT)</b> را وارد کنید:\nمثال: 2.50",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )


@router.message(AddProductSG.price_usdt)
async def process_prod_price_usdt(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    raw = (message.text or "").strip()
    try:
        price_usdt = Decimal(raw)
        if not price_usdt.is_finite() or not 0 <= price_usdt < Decimal("1e14"):
            raise ValueError()
    except Exception:
        await message.answer(
            "❌ لطفاً قیمت تتری را به‌صورت عددی وارد کنید (مثال: 2.50):",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    title_val = data.get("title")
    price_irr = data.get("price_irr")

    if not title_val or price_irr is None:
        await state.clear()
        await message.answer(
            "❌ نشست شما منقضی شده است. لطفاً دوباره تلاش کنید.",
            reply_markup=get_admin_main_kb(),
            parse_mode="HTML",
        )
        return

    random_hex = secrets.token_hex(4)
    slug = f"prod-{random_hex}"

    new_product = Product(
        title=title_val,
        slug=slug,
        description=data.get("description"),
        price_irr=price_irr,
        price_usdt=float(price_usdt),
        is_active=True,
    )
    session.add(new_product)
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ محصول <b>{html.quote(new_product.title)}</b> با موفقیت ایجاد شد.",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# 5. Licenses Management
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_licenses_main", "admin:licenses"}))
async def show_licenses_menu(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    products = (await session.execute(select(Product).order_by(Product.id))).scalars().all()

    if not products:
        await call.answer("هیچ محصولی ثبت نشده است.", show_alert=True)
        return

    await call.message.edit_text(
        "🔑 جهت مشاهده یا افزودن لایسنس، محصول مورد نظر را انتخاب کنید:",
        reply_markup=get_licenses_select_product_kb(products),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith(("lic_prod_select:", "admin:lic:select:", "lic_add_to:")))
async def start_add_license(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        prod_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه محصول نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    await state.update_data(product_id=prod_id)
    await state.set_state(AddLicenseSG.licenses_text)

    await call.message.edit_text(
        f"🔑 <b>افزودن لایسنس برای:</b> {html.quote(product.title)}\n\n"
        f"لطفاً کدهای لایسنس را ارسال کنید.\n"
        f"⚠️ <b>هر لایسنس را در یک خط مجزا بنویسید.</b>",
        reply_markup=get_cancel_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(AddLicenseSG.licenses_text)
async def process_bulk_licenses(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    if not message.text:
        await message.answer(
            "❌ لطفاً کدهای لایسنس را به‌صورت متنی ارسال کنید:",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    lines = [line.strip() for line in message.text.split("\n") if line.strip()]
    if not lines:
        await message.answer(
            "❌ هیچ کد لایسنس معتبری دریافت نشد. دوباره ارسال کنید:",
            reply_markup=get_cancel_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    prod_id = data.get("product_id")
    if not prod_id:
        await state.clear()
        await message.answer(
            "❌ نشست شما منقضی شده است. لطفاً دوباره تلاش کنید.",
            reply_markup=get_admin_main_kb(),
            parse_mode="HTML",
        )
        return

    new_licenses = [
        License(product_id=prod_id, key=code, is_used=False)
        for code in lines
    ]
    session.add_all(new_licenses)
    await session.commit()
    await state.clear()

    await message.answer(
        f"🎉 <b>{len(new_licenses)} عدد لایسنس جدید با موفقیت به دیتابیس اضافه شد.</b>",
        reply_markup=get_admin_main_kb(),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# 6. Consultation Leads
# ---------------------------------------------------------------------------

LEAD_STATUS_MAP: dict[LeadStatus, str] = {
    LeadStatus.NEW: "🆕 جدید",
    LeadStatus.PENDING_ADMIN: "⏳ در انتظار بررسی",
    LeadStatus.IN_PROGRESS: "⏳ در حال بررسی",
    LeadStatus.DONE: "✅ بررسی شد",
    LeadStatus.REJECTED: "❌ رد شده",
    LeadStatus.ANSWERED: "✅ پاسخ داده شده",
}


async def _render_leads_list(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        return

    stmt = (
        select(ConsultationLead)
        .order_by(ConsultationLead.created_at.desc())
        .limit(15)
    )
    leads = (await session.execute(stmt)).scalars().all()

    if not leads:
        await call.message.edit_text("هیچ درخواستی ثبت نشده است.", reply_markup=get_admin_main_kb(), parse_mode="HTML")
        return

    await call.message.edit_text(
        "📞 <b>آخرین درخواست‌های مشاوره:</b>",
        reply_markup=get_admin_leads_kb(leads),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"admin_leads", "admin:consultations"}))
async def show_leads(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    await _render_leads_list(call, session)
    await call.answer()


@router.callback_query(F.data.startswith("lead_view:"))
async def view_lead(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        lead_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه درخواست نامعتبر است.", show_alert=True)
        return

    lead = await session.scalar(
        select(ConsultationLead).where(ConsultationLead.id == lead_id)
    )

    if not lead:
        await call.answer("❌ درخواست یافت نشد.", show_alert=True)
        return

    status_display = LEAD_STATUS_MAP.get(
        lead.status,
        str(lead.status.value if hasattr(lead.status, "value") else lead.status)
    )

    text = (
        f"👤 <b>درخواست مشاوره #{lead.id}</b>\n\n"
        f"👤 <b>نام:</b> {html.quote(lead.full_name)}\n"
        f"📞 <b>شماره تماس:</b> <code>{html.quote(lead.phone or 'ثبت نشده')}</code>\n"
        f"🎯 <b>موضوع:</b> {html.quote(lead.topic or 'عمومی')}\n"
        f"📝 <b>توضیحات:</b> {html.quote(lead.notes or '-')}\n"
        f"📌 <b>وضعیت:</b> {html.quote(status_display)}"
    )

    await call.message.edit_text(text, reply_markup=get_lead_action_kb(lead_id), parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data.startswith("lead_status:"))
async def update_lead_status(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        parts = call.data.split(":")
        lead_id = int(parts[1])
        status_str = parts[2]
    except (ValueError, IndexError):
        await call.answer("❌ داده‌های درخواست نامعتبر است.", show_alert=True)
        return

    try:
        new_status = LeadStatus(status_str)
    except ValueError:
        await call.answer("❌ وضعیت نامعتبر است.", show_alert=True)
        return

    lead = await session.scalar(
        select(ConsultationLead).where(ConsultationLead.id == lead_id)
    )
    if not lead:
        await call.answer("❌ درخواست یافت نشد.", show_alert=True)
        return

    await session.execute(
        update(ConsultationLead)
        .where(ConsultationLead.id == lead_id)
        .values(status=new_status)
    )
    await session.commit()
    await call.answer("✅ وضعیت درخواست با موفقیت به روز شد.")
    await _render_leads_list(call, session)


# ---------------------------------------------------------------------------
# 7. Withdrawal Requests Management
# ---------------------------------------------------------------------------

async def _render_withdrawals_list(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        return

    stmt = (
        select(WithdrawalRequest)
        .where(WithdrawalRequest.status == WithdrawalStatus.PENDING)
        .order_by(WithdrawalRequest.created_at.desc())
    )
    requests = (await session.execute(stmt)).scalars().all()

    if not requests:
        await call.message.edit_text(
            "هیچ درخواست برداشتی در انتظار تسویه نیست.",
            reply_markup=get_admin_main_kb(),
            parse_mode="HTML",
        )
        return

    builder = InlineKeyboardBuilder()
    for req in requests:
        method_label = "TRC20" if req.payout_method == "payout_trc20" else "شبا"
        builder.button(
            text=f"⏳ #{req.id} | {int(req.amount):,} تومان ({method_label})",
            callback_data=f"withdrawal_view:{req.id}",
        )
    builder.button(text="🔙 بازگشت", callback_data="admin_main")
    builder.adjust(1)

    await call.message.edit_text(
        "📤 <b>لیست درخواست‌های برداشت در انتظار تسویه:</b>\n"
        "جهت بررسی و تعیین تکلیف روی درخواست موردنظر کلیک کنید:",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"admin_withdrawals", "admin:withdrawals"}))
async def show_withdrawals(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    await _render_withdrawals_list(call, session)
    await call.answer()


@router.callback_query(F.data.startswith("withdrawal_view:"))
async def view_withdrawal(call: CallbackQuery, session: AsyncSession) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        req_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه درخواست نامعتبر است.", show_alert=True)
        return

    req = await session.scalar(
        select(WithdrawalRequest).where(WithdrawalRequest.id == req_id)
    )

    if not req:
        await call.answer("❌ درخواست یافت نشد.", show_alert=True)
        return

    user = await session.scalar(select(User).where(User.id == req.user_id))
    user_info = (
        f"<code>{user.telegram_id}</code> (@{html.quote(user.username)})"
        if user and user.username
        else f"<code>{user.telegram_id if user else 'نامشخص'}</code>"
    )

    method_title = "TRC20 (ترون)" if req.payout_method == "payout_trc20" else "شماره شبا"
    payout_address_str = html.quote(req.payout_address or "ثبت نشده")

    text = (
        f"📤 <b>جزئیات درخواست برداشت #{req.id}</b>\n\n"
        f"👤 <b>کاربر:</b> {user_info}\n"
        f"💰 <b>مبلغ:</b> <b>{int(req.amount):,} تومان</b>\n"
        f"💳 <b>روش تسویه:</b> {method_title}\n"
        f"📍 <b>آدرس/شبا:</b> <code>{payout_address_str}</code>\n"
        f"📌 <b>وضعیت:</b> {req.status.value if hasattr(req.status, 'value') else req.status}"
    )

    builder = InlineKeyboardBuilder()
    if req.status == WithdrawalStatus.PENDING:
        builder.button(text="✅ تأیید و پرداخت شد", callback_data=f"withdrawal_approve:{req.id}")
        builder.button(text="❌ رد و عودت وجه", callback_data=f"withdrawal_reject:{req.id}")
        builder.button(text="🔙 بازگشت به لیست", callback_data="admin_withdrawals")
        builder.adjust(2, 1)
    else:
        builder.button(text="🔙 بازگشت به لیست", callback_data="admin_withdrawals")
        builder.adjust(1)

    await call.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
    await call.answer()


@router.callback_query(F.data.startswith("withdrawal_approve:"))
async def approve_withdrawal(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        req_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه درخواست نامعتبر است.", show_alert=True)
        return

    req = await session.scalar(
        select(WithdrawalRequest).where(WithdrawalRequest.id == req_id).with_for_update()
    )

    if not req or req.status != WithdrawalStatus.PENDING:
        await call.answer("❌ این درخواست معتبر نیست یا قبلاً تعیین تکلیف شده است.", show_alert=True)
        return

    # ✅ اصلاح باگ Enum (تغییر APPROVED به PAID)
    req.status = WithdrawalStatus.PAID
    await session.commit()

    user = await session.scalar(select(User).where(User.id == req.user_id))
    if user:
        try:
            await bot.send_message(
                chat_id=user.telegram_id,
                text=(
                    f"🎉 <b>درخواست برداشت شما واریز شد!</b>\n\n"
                    f"🆔 کد پیگیری: <code>{req.id}</code>\n"
                    f"💰 مبلغ: <b>{int(req.amount):,} تومان</b>\n\n"
                    f"✅ مبلغ درخواستی با موفقیت به حساب/کیف‌پول شما واریز گردید."
                ),
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.error("Failed to send withdrawal approval notice to user %s: %s", user.telegram_id, exc)

    await call.answer("✅ درخواست تسویه شد و پیام واریز برای کاربر ارسال گردید.", show_alert=True)
    await _render_withdrawals_list(call, session)


@router.callback_query(F.data.startswith("withdrawal_reject:"))
async def reject_withdrawal(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    if not call.message:
        await call.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        req_id = int(call.data.split(":")[-1])
    except (ValueError, IndexError):
        await call.answer("❌ شناسه درخواست نامعتبر است.", show_alert=True)
        return

    req = await session.scalar(
        select(WithdrawalRequest).where(WithdrawalRequest.id == req_id).with_for_update()
    )

    if not req or req.status != WithdrawalStatus.PENDING:
        await call.answer("❌ این درخواست معتبر نیست یا قبلاً تعیین تکلیف شده است.", show_alert=True)
        return

    user = await session.scalar(select(User).where(User.id == req.user_id).with_for_update().execution_options(populate_existing=True))

    req.status = WithdrawalStatus.REJECTED
    if user:
        user.wallet_balance += req.amount

    await session.commit()

    if user:
        try:
            await bot.send_message(
                chat_id=user.telegram_id,
                text=(
                    f"❌ <b>درخواست برداشت شما رد شد.</b>\n\n"
                    f"🆔 کد پیگیری: <code>{req.id}</code>\n"
                    f"💰 مبلغ: <b>{int(req.amount):,} تومان</b>\n\n"
                    f"🔄 مبلغ درخواستی به موجودی کیف پول شما بازگردانده شد."
                ),
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.error("Failed to send withdrawal rejection notice to user %s: %s", user.telegram_id, exc)

    await call.answer("❌ درخواست رد شد و مبلغ به کیف پول کاربر عودت داده شد.", show_alert=True)
    await _render_withdrawals_list(call, session)