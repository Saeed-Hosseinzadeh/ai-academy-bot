# ===========================================================================
# bot/handlers/discount_handlers.py
# ---------------------------------------------------------------------------
# Discount code processing engine.
# ===========================================================================

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional, Sequence

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.admin_filter import IsAdmin
from bot.keyboards.payment_kb import get_payment_method_kb
from bot.keyboards.reply import get_main_menu_keyboard as get_main_menu
from database.models import DiscountCode, Product

logger = logging.getLogger(__name__)

router = Router()

CURRENCY_LABEL = "تومان"
CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
UNLIMITED_TOKENS = {"0", "-", "نامحدود", "unlimited", "بی نهایت"}


# ===========================================================================
# User-facing FSM (applying a discount code at checkout)
# ===========================================================================
class DiscountState(StatesGroup):
    waiting_for_discount_code = State()


def _get_discount_cancel_kb(product_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ انصراف و بازگشت به خرید",
                    callback_data=f"select_product:{product_id}",
                )
            ]
        ]
    )


@router.callback_query(F.data.startswith("apply_discount:"))
async def prompt_discount_code(callback: CallbackQuery, state: FSMContext) -> None:
    """Ask the user to type a discount code for the selected product."""
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        product_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("❌ شناسه محصول نامعتبر است", show_alert=True)
        return

    await state.update_data(discount_product_id=product_id)
    await state.set_state(DiscountState.waiting_for_discount_code)

    await callback.message.edit_text(
        "🎟 <b>اعمال کد تخفیف</b>\n\n"
        "لطفاً کد تخفیف خود را به صورت متنی ارسال کنید:",
        reply_markup=_get_discount_cancel_kb(product_id),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(DiscountState.waiting_for_discount_code, F.text)
async def process_discount_code_submission(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    """Validate the submitted discount code and calculate the new price."""
    raw_code = (message.text or "").strip().upper()
    if not raw_code:
        await message.answer("❌ لطفاً یک کد تخفیف معتبر وارد کنید.")
        return

    data = await state.get_data()
    product_id = data.get("discount_product_id")

    if not product_id:
        await state.clear()
        await message.answer(
            "❌ نشست تخفیف منقضی شده است. لطفاً فرآیند خرید را مجدداً آغاز کنید.",
            reply_markup=get_main_menu(),
        )
        return

    product = await session.get(Product, int(product_id))
    if not product or not product.is_active:
        await state.clear()
        await message.answer(
            "❌ محصول مورد نظر یافت نشد یا غیرفعال است.",
            reply_markup=get_main_menu(),
        )
        return

    stmt = select(DiscountCode).where(
        DiscountCode.code == raw_code,
        DiscountCode.is_active.is_(True),
    )
    result = await session.execute(stmt)
    discount: Optional[DiscountCode] = result.scalar_one_or_none()

    now_utc = datetime.now(timezone.utc)

    if not discount:
        await message.answer(
            "❌ کد تخفیف وارد شده نامعتبر است یا وجود ندارد.",
            reply_markup=_get_discount_cancel_kb(product.id),
        )
        return

    # Check expiration with timezone handling
    if discount.expires_at:
        discount_expires_at = (
            discount.expires_at.replace(tzinfo=timezone.utc)
            if discount.expires_at.tzinfo is None
            else discount.expires_at
        )
        if discount_expires_at < now_utc:
            await message.answer(
                "❌ مهلت استفاده از این کد تخفیف به پایان رسیده است.",
                reply_markup=_get_discount_cancel_kb(product.id),
            )
            return

    if discount.max_usage is not None and discount.used_count >= discount.max_usage:
        await message.answer(
            "❌ ظرفیت استفاده از این کد تخفیف تکمیل شده است.",
            reply_markup=_get_discount_cancel_kb(product.id),
        )
        return

    original_price = Decimal(str(product.price_irr))

    # Calculate discounted price
    if discount.discount_percent is not None and discount.discount_percent > 0:
        percent = Decimal(str(discount.discount_percent))
        discounted_price = original_price * (Decimal("1") - percent / Decimal("100"))
    elif discount.discount_amount is not None and discount.discount_amount > 0:
        discounted_price = original_price - Decimal(str(discount.discount_amount))
    else:
        discounted_price = original_price

    discounted_price = max(Decimal("0"), discounted_price)
    discounted_price = discounted_price.quantize(Decimal("1"), rounding=ROUND_HALF_UP)

    await state.update_data(
        applied_discount_code=discount.code,
        applied_discount_id=discount.id,
        original_price=str(original_price),
        final_price_irr=str(discounted_price),
        final_price_usdt=str(product.price_usdt * discounted_price / original_price if original_price and product.price_usdt else 0),
        product_id=product.id,
    )
    await state.set_state(None)

    text = (
        f"✅ <b>کد تخفیف با موفقیت اعمال شد!</b>\n\n"
        f"📦 <b>محصول:</b> {product.title}\n"
        f"💵 <b>قیمت اصلی:</b> {original_price:,.0f} {CURRENCY_LABEL}\n"
        f"🎟 <b>قیمت با تخفیف:</b> {discounted_price:,.0f} {CURRENCY_LABEL}\n\n"
        f"لطفاً روش پرداخت را انتخاب کنید:"
    )

    await message.answer(
        text,
        reply_markup=get_payment_method_kb(product.id),
        parse_mode="HTML",
    )


@router.message(DiscountState.waiting_for_discount_code)
async def process_discount_code_invalid_content(message: Message) -> None:
    """Fallback for non-text content while a discount code is expected."""
    await message.answer("❌ لطفاً کد تخفیف را به صورت متن ارسال کنید.")


# ===========================================================================
# Admin: Discount Code Management
# ===========================================================================
class AdminDiscountSG(StatesGroup):
    entering_code_name = State()
    selecting_discount_type = State()
    entering_discount_value = State()
    entering_usage_limit = State()
    entering_expiration_date = State()
    confirming_discount = State()


def _get_admin_cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ انصراف", callback_data="discount_cancel_flow")]]
    )


def _get_discount_type_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 درصدی (%)", callback_data="discount_type:percent"),
                InlineKeyboardButton(text="💰 مقدار ثابت", callback_data="discount_type:fixed"),
            ],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="discount_cancel_flow")],
        ]
    )


def _get_discount_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ تأیید و ایجاد کد", callback_data="discount_confirm")],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="discount_cancel_flow")],
        ]
    )


def _get_discount_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ افزودن کد تخفیف جدید", callback_data="discount_add")],
            [InlineKeyboardButton(text="📋 لیست کدهای تخفیف", callback_data="discount_list")],
            [InlineKeyboardButton(text="🔙 بازگشت به پنل مدیریت", callback_data="admin_main")],
        ]
    )


def _get_discount_list_kb(discounts: Sequence[DiscountCode]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for d in discounts:
        icon = "🟢" if d.is_active else "🔴"
        usage = f"{d.used_count}/{d.max_usage}" if d.max_usage is not None else f"{d.used_count}/∞"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{icon} {d.code} ({usage})",
                    callback_data=f"discount_manage:{d.id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="➕ افزودن کد جدید", callback_data="discount_add")])
    rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="discount_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _get_discount_manage_kb(discount: DiscountCode) -> InlineKeyboardMarkup:
    toggle_text = "🔴 غیرفعال‌سازی" if discount.is_active else "🟢 فعال‌سازی"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=toggle_text, callback_data=f"discount_toggle:{discount.id}")],
            [InlineKeyboardButton(text="🗑 حذف کامل", callback_data=f"discount_delete_ask:{discount.id}")],
            [InlineKeyboardButton(text="🔙 بازگشت به لیست", callback_data="discount_list")],
        ]
    )


def _get_discount_delete_confirm_kb(discount_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ بله، حذف شود", callback_data=f"discount_delete_confirm:{discount_id}"
                ),
                InlineKeyboardButton(text="❌ انصراف", callback_data=f"discount_manage:{discount_id}"),
            ]
        ]
    )


def _format_discount_detail(discount: DiscountCode) -> str:
    if discount.discount_percent is not None:
        value_line = f"📊 نوع: درصدی ({discount.discount_percent}%)"
    elif discount.discount_amount is not None:
        value_line = f"💰 نوع: مقدار ثابت ({discount.discount_amount:,.0f} {CURRENCY_LABEL})"
    else:
        value_line = "⚠️ نوع تخفیف نامشخص"

    usage_line = (
        f"👥 استفاده‌شده: {discount.used_count}/{discount.max_usage}"
        if discount.max_usage is not None
        else f"👥 استفاده‌شده: {discount.used_count} (بدون محدودیت)"
    )

    expiry_line = (
        f"⏰ انقضا: {discount.expires_at.strftime('%Y-%m-%d %H:%M UTC')}"
        if discount.expires_at
        else "⏰ انقضا: ندارد"
    )

    status_line = "✅ وضعیت: فعال" if discount.is_active else "⛔️ وضعیت: غیرفعال"

    return (
        f"🎟 <b>کد: {discount.code}</b>\n\n"
        f"{value_line}\n"
        f"{usage_line}\n"
        f"{expiry_line}\n"
        f"{status_line}"
    )


# ---------------------------------------------------------------------------
# Menu entry points
# ---------------------------------------------------------------------------
@router.message(Command("discounts"), IsAdmin())
async def admin_discount_menu_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "🎟 <b>مدیریت کدهای تخفیف</b>\n\nیکی از گزینه‌های زیر را انتخاب کنید:",
        reply_markup=_get_discount_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "discount_menu", IsAdmin())
async def admin_discount_menu_cb(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    await state.clear()
    await callback.answer()
    await callback.message.edit_text(
        "🎟 <b>مدیریت کدهای تخفیف</b>\n\nیکی از گزینه‌های زیر را انتخاب کنید:",
        reply_markup=_get_discount_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "discount_cancel_flow", IsAdmin())
async def admin_discount_cancel_flow(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        await callback.answer("عملیات لغو شد.")
        return
    await state.clear()
    await callback.answer("عملیات لغو شد.")
    await callback.message.edit_text(
        "🎟 <b>مدیریت کدهای تخفیف</b>\n\nیکی از گزینه‌های زیر را انتخاب کنید:",
        reply_markup=_get_discount_menu_kb(),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# Creation FSM
# ---------------------------------------------------------------------------
@router.callback_query(F.data == "discount_add", IsAdmin())
async def admin_discount_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminDiscountSG.entering_code_name)
    await callback.answer()
    await callback.message.edit_text(
        "🆕 <b>ایجاد کد تخفیف جدید</b>\n\n"
        "لطفاً نام کد تخفیف را وارد کنید (فقط حروف/اعداد انگلیسی، خط تیره و زیرخط، ۳ تا ۶۴ کاراکتر):",
        reply_markup=_get_admin_cancel_kb(),
        parse_mode="HTML",
    )


@router.message(AdminDiscountSG.entering_code_name, IsAdmin(), F.text)
async def admin_discount_code_name_received(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    code = message.text.strip().upper()

    if not CODE_PATTERN.match(code):
        await message.answer(
            "❌ فرمت کد نامعتبر است. فقط حروف/اعداد انگلیسی، خط تیره و زیرخط، ۳ تا ۶۴ کاراکتر مجاز است. دوباره وارد کنید:",
            reply_markup=_get_admin_cancel_kb(),
        )
        return

    existing = await session.execute(select(DiscountCode.id).where(DiscountCode.code == code))
    if existing.scalar_one_or_none() is not None:
        await message.answer(
            "❌ این کد از قبل وجود دارد. لطفاً یک کد دیگر وارد کنید:",
            reply_markup=_get_admin_cancel_kb(),
        )
        return

    await state.update_data(new_code=code)
    await state.set_state(AdminDiscountSG.selecting_discount_type)
    await message.answer(
        "نوع تخفیف را انتخاب کنید:",
        reply_markup=_get_discount_type_kb(),
    )


@router.callback_query(
    AdminDiscountSG.selecting_discount_type,
    F.data.startswith("discount_type:"),
    IsAdmin(),
)
async def admin_discount_type_selected(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return
    discount_type = callback.data.split(":", 1)[1]
    await state.update_data(discount_type=discount_type)
    await state.set_state(AdminDiscountSG.entering_discount_value)
    await callback.answer()

    if discount_type == "percent":
        prompt = "لطفاً درصد تخفیف را وارد کنید (عددی بین ۱ تا ۱۰۰):"
    else:
        prompt = f"لطفاً مقدار ثابت تخفیف را به {CURRENCY_LABEL} وارد کنید (عدد مثبت):"

    await callback.message.edit_text(prompt, reply_markup=_get_admin_cancel_kb())


@router.message(AdminDiscountSG.entering_discount_value, IsAdmin(), F.text)
async def admin_discount_value_received(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    discount_type = data.get("discount_type")

    raw = message.text.strip().replace(",", "").replace("،", "")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        await message.answer("❌ مقدار واردشده معتبر نیست. یک عدد وارد کنید:")
        return

    if discount_type == "percent":
        if value <= 0 or value > 100:
            await message.answer("❌ درصد تخفیف باید بین ۱ تا ۱۰۰ باشد. دوباره وارد کنید:")
            return
    else:
        if value <= 0:
            await message.answer("❌ مقدار تخفیف باید مثبت باشد. دوباره وارد کنید:")
            return

    await state.update_data(discount_value=str(value))
    await state.set_state(AdminDiscountSG.entering_usage_limit)
    await message.answer(
        "حداکثر تعداد دفعات استفاده از این کد را وارد کنید.\n"
        "برای عدم محدودیت، عدد 0 یا «نامحدود» را ارسال کنید:",
        reply_markup=_get_admin_cancel_kb(),
    )


@router.message(AdminDiscountSG.entering_usage_limit, IsAdmin(), F.text)
async def admin_discount_usage_limit_received(message: Message, state: FSMContext) -> None:
    raw = message.text.strip()

    if raw in UNLIMITED_TOKENS:
        max_usage: Optional[int] = None
    else:
        try:
            max_usage = int(raw)
        except ValueError:
            await message.answer("❌ لطفاً یک عدد صحیح مثبت وارد کنید، یا «نامحدود» را ارسال کنید:")
            return
        if max_usage <= 0:
            await message.answer("❌ عدد باید مثبت باشد، یا «نامحدود» را ارسال کنید:")
            return

    await state.update_data(max_usage=max_usage)
    await state.set_state(AdminDiscountSG.entering_expiration_date)
    await message.answer(
        "تاریخ انقضای کد را به فرمت YYYY-MM-DD وارد کنید (میلادی).\n"
        "برای عدم انقضا، «نامحدود» را ارسال کنید:",
        reply_markup=_get_admin_cancel_kb(),
    )


@router.message(AdminDiscountSG.entering_expiration_date, IsAdmin(), F.text)
async def admin_discount_expiration_received(
    message: Message,
    state: FSMContext,
) -> None:
    raw = message.text.strip()

    expires_at: Optional[datetime] = None
    if raw not in UNLIMITED_TOKENS:
        try:
            parsed = datetime.strptime(raw, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, tzinfo=timezone.utc
            )
        except ValueError:
            await message.answer(
                "❌ فرمت تاریخ نامعتبر است. مثال صحیح: 2026-12-31\n"
                "یا «نامحدود» را ارسال کنید:"
            )
            return
        if parsed <= datetime.now(timezone.utc):
            await message.answer("❌ تاریخ انقضا باید در آینده باشد. دوباره وارد کنید:")
            return
        expires_at = parsed

    await state.update_data(expires_at=expires_at.isoformat() if expires_at else None)
    await state.set_state(AdminDiscountSG.confirming_discount)

    data = await state.get_data()
    code = data.get("new_code")
    discount_type = data.get("discount_type")
    value = data.get("discount_value")
    max_usage = data.get("max_usage")

    type_label = "درصدی" if discount_type == "percent" else "مقدار ثابت"
    value_label = f"{value}%" if discount_type == "percent" else f"{Decimal(value):,.0f} {CURRENCY_LABEL}"
    max_usage_label = str(max_usage) if max_usage is not None else "نامحدود"
    expiry_label = expires_at.strftime("%Y-%m-%d") if expires_at else "ندارد"

    summary = (
        "📋 <b>تأیید ایجاد کد تخفیف</b>\n\n"
        f"🎟 کد: <code>{code}</code>\n"
        f"📊 نوع: {type_label}\n"
        f"💵 مقدار: {value_label}\n"
        f"👥 حداکثر استفاده: {max_usage_label}\n"
        f"⏰ تاریخ انقضا: {expiry_label}\n\n"
        "در صورت تأیید، کد بلافاصله فعال خواهد شد."
    )

    await message.answer(summary, reply_markup=_get_discount_confirm_kb(), parse_mode="HTML")


@router.callback_query(
    AdminDiscountSG.confirming_discount,
    F.data == "discount_confirm",
    IsAdmin(),
)
async def admin_discount_confirm(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    data = await state.get_data()
    code = data.get("new_code")
    discount_type = data.get("discount_type")
    value = Decimal(data.get("discount_value"))
    max_usage = data.get("max_usage")
    expires_at_raw = data.get("expires_at")
    expires_at = datetime.fromisoformat(expires_at_raw) if expires_at_raw else None

    existing = await session.execute(select(DiscountCode.id).where(DiscountCode.code == code))
    if existing.scalar_one_or_none() is not None:
        await state.clear()
        await callback.answer("این کد در این فاصله توسط کاربر دیگری ثبت شده است.", show_alert=True)
        await callback.message.edit_text(
            "❌ این کد در این فاصله ثبت شده است. لطفاً دوباره تلاش کنید.",
            reply_markup=_get_discount_menu_kb(),
        )
        return

    new_discount = DiscountCode(
        code=code,
        discount_percent=value if discount_type == "percent" else None,
        discount_amount=value if discount_type == "fixed" else None,
        max_usage=max_usage,
        used_count=0,
        is_active=True,
        expires_at=expires_at,
    )
    session.add(new_discount)
    await session.commit()

    await state.clear()
    await callback.answer("✅ کد تخفیف ایجاد شد.")
    await callback.message.edit_text(
        f"✅ کد تخفیف <code>{code}</code> با موفقیت ایجاد و فعال شد.",
        reply_markup=_get_discount_menu_kb(),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# Listing / management / deactivation / deletion
# ---------------------------------------------------------------------------
@router.callback_query(F.data == "discount_list", IsAdmin())
async def admin_discount_list(callback: CallbackQuery, session: AsyncSession) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    result = await session.execute(
        select(DiscountCode).order_by(DiscountCode.id.desc()).limit(30)
    )
    discounts = result.scalars().all()

    await callback.answer()

    if not discounts:
        await callback.message.edit_text(
            "هیچ کد تخفیفی ثبت نشده است.",
            reply_markup=_get_discount_menu_kb(),
        )
        return

    await callback.message.edit_text(
        "📋 <b>لیست کدهای تخفیف</b>\n\nبرای مشاهده یا مدیریت، روی کد مورد نظر کلیک کنید:",
        reply_markup=_get_discount_list_kb(discounts),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("discount_manage:"), IsAdmin())
async def admin_discount_manage(callback: CallbackQuery, session: AsyncSession) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        discount_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("خطا در شناسه کد تخفیف", show_alert=True)
        return

    discount = await session.get(DiscountCode, discount_id)
    if not discount:
        await callback.answer("کد تخفیف یافت نشد.", show_alert=True)
        return

    await callback.answer()
    await callback.message.edit_text(
        _format_discount_detail(discount),
        reply_markup=_get_discount_manage_kb(discount),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("discount_toggle:"), IsAdmin())
async def admin_discount_toggle(callback: CallbackQuery, session: AsyncSession) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        discount_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("خطا در شناسه", show_alert=True)
        return

    discount = await session.get(DiscountCode, discount_id)
    if not discount:
        await callback.answer("کد تخفیف یافت نشد.", show_alert=True)
        return

    discount.is_active = not discount.is_active
    await session.commit()

    status_text = "فعال" if discount.is_active else "غیرفعال"
    await callback.answer(f"کد تخفیف {status_text} شد.")
    await callback.message.edit_text(
        _format_discount_detail(discount),
        reply_markup=_get_discount_manage_kb(discount),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("discount_delete_ask:"), IsAdmin())
async def admin_discount_delete_ask(callback: CallbackQuery, session: AsyncSession) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        discount_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("خطا در شناسه", show_alert=True)
        return

    discount = await session.get(DiscountCode, discount_id)
    if not discount:
        await callback.answer("کد تخفیف یافت نشد.", show_alert=True)
        return

    await callback.answer()
    await callback.message.edit_text(
        f"⚠️ <b>آیا از حذف کامل کد تخفیف <code>{discount.code}</code> اطمینان دارید؟</b>\n"
        f"این عملیات قابل بازگشت نیست.",
        reply_markup=_get_discount_delete_confirm_kb(discount.id),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("discount_delete_confirm:"), IsAdmin())
async def admin_discount_delete_confirm(callback: CallbackQuery, session: AsyncSession) -> None:
    if not callback.message:
        await callback.answer("❌ خطا در پردازش درخواست", show_alert=True)
        return

    try:
        discount_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("خطا در شناسه", show_alert=True)
        return

    discount = await session.get(DiscountCode, discount_id)
    if discount:
        await session.delete(discount)
        await session.commit()
        await callback.answer("✅ کد تخفیف حذف شد.")
    else:
        await callback.answer("کد تخفیف قبلاً حذف شده است.")

    result = await session.execute(
        select(DiscountCode).order_by(DiscountCode.id.desc()).limit(30)
    )
    discounts = result.scalars().all()

    if not discounts:
        await callback.message.edit_text(
            "هیچ کد تخفیفی یافت نشد.",
            reply_markup=_get_discount_menu_kb(),
        )
    else:
        await callback.message.edit_text(
            "📋 <b>لیست کدهای تخفیف</b>",
            reply_markup=_get_discount_list_kb(discounts),
            parse_mode="HTML",
        )