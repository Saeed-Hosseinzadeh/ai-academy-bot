from __future__ import annotations

import logging
from html import escape
from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.admin_filter import IsAdmin
from database.models import Invoice, InvoiceStatus, PaymentMethod, Product, User

logger = logging.getLogger(__name__)

router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class AdminUserSearchState(StatesGroup):
    waiting_for_user_id = State()


class AdminWalletChargeState(StatesGroup):
    waiting_for_amount = State()


def get_user_management_kb(user_id: int, is_banned: bool) -> InlineKeyboardMarkup:
    ban_action_text = "🟢 رفع مسدودیت" if is_banned else "🚫 مسدودسازی کاربر"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🧾 تاریخچه خرید", callback_data=f"admin_history:{user_id}:0")],
            [
                InlineKeyboardButton(
                    text=ban_action_text,
                    callback_data=f"admin_toggle_ban:{user_id}",
                ),
                InlineKeyboardButton(
                    text="💰 شارژ کیف پول",
                    callback_data=f"admin_charge_wallet:{user_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔄 به‌روزرسانی اطلاعات",
                    callback_data=f"admin_refresh_user:{user_id}",
                )
            ],
        ]
    )


async def render_user_profile(user_id: int, session: AsyncSession) -> tuple[str, InlineKeyboardMarkup | None]:
    # Query user data
    user_stmt = select(User).where(User.id == user_id)
    user_res = await session.execute(user_stmt)
    user = user_res.scalar_one_or_none()

    if not user:
        return "❌ کاربری با این شناسه در دیتابیس یافت نشد.", None

    # Count successful orders
    orders_count_stmt = select(func.count(Invoice.id)).where(
        Invoice.telegram_id == user.telegram_id,
        Invoice.status == InvoiceStatus.PAID,
    )
    orders_count_res = await session.execute(orders_count_stmt)
    successful_orders_count = orders_count_res.scalar_one() or 0

    ban_status_text = "⛔️ مسدود شده" if user.is_banned else "✅ فعال"
    profile_text = (
        f"👤 <b>اطلاعات کاربر</b> <code>{user.telegram_id}</code>\n\n"
        f"🔖 <b>نام کامل:</b> {escape(user.full_name or 'ثبت نشده')}\n"
        f"🏷 <b>نام کاربری:</b> @{escape(user.username or 'ندارد')}\n"
        f"💵 <b>موجودی کیف پول:</b> {user.wallet_balance:,.2f} تومان\n"
        f"📦 <b>تعداد خریدهای موفق:</b> {successful_orders_count}\n"
        f"🚦 <b>وضعیت حساب:</b> {ban_status_text}\n"
        f"📅 <b>تاریخ عضویت:</b> {user.created_at.strftime('%Y-%m-%d %H:%M UTC')}"
    )

    kb = get_user_management_kb(user.id, user.is_banned)
    return profile_text, kb


@router.message(F.text == "/manage_user")
async def start_user_lookup(message: Message, state: FSMContext) -> None:

    await state.set_state(AdminUserSearchState.waiting_for_user_id)
    await message.answer(
        "🔍 لطفاً <b>آیدی عددی تلگرام (Numeric Telegram ID)</b> کاربر را وارد کنید:\n"
        "جهت لغو دستور /cancel را ارسال کنید.",
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_manage_user")
async def open_lookup(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminUserSearchState.waiting_for_user_id)
    await callback.message.answer("شناسه عددی تلگرام کاربر را وارد کنید. برای لغو /cancel را بفرستید.")
    await callback.answer()


@router.callback_query(F.data.startswith("admin_history:"))
async def purchase_history(callback: CallbackQuery, session: AsyncSession) -> None:
    _, user_raw, page_raw = callback.data.split(":")
    user_id, page = int(user_raw), int(page_raw)
    rows = (await session.execute(
        select(Invoice, Product.title).join(Product)
        .join(User, User.telegram_id == Invoice.telegram_id)
        .where(User.id == user_id, Invoice.status == InvoiceStatus.PAID)
        .order_by(Invoice.id.desc()).offset(page * 8).limit(9)
    )).all()
    lines = ["🧾 تاریخچه خرید"]
    for inv, title in rows[:8]:
        currency = "USDT" if inv.payment_method in (PaymentMethod.CRYPTO, PaymentMethod.USDT) else "تومان"
        lines.append(f"#{inv.id} · {inv.paid_at or inv.created_at:%Y-%m-%d} · {escape(title)} · {inv.amount:,} {currency}")
    if not rows:
        lines.append("خریدی ثبت نشده است.")
    buttons = []
    if page:
        buttons.append(InlineKeyboardButton(text="قبلی", callback_data=f"admin_history:{user_id}:{page-1}"))
    if len(rows) > 8:
        buttons.append(InlineKeyboardButton(text="بعدی", callback_data=f"admin_history:{user_id}:{page+1}"))
    back = InlineKeyboardButton(text="بازگشت به کاربر", callback_data=f"admin_refresh_user:{user_id}")
    await callback.message.edit_text("\n".join(lines), parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=([buttons] if buttons else []) + [[back]]))
    await callback.answer()


@router.message(AdminUserSearchState.waiting_for_user_id, F.text)
async def process_user_id_search(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:

    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ عملیات جستجوی کاربر لغو شد.")
        return

    raw_id = (message.text or "").strip()
    if not raw_id.isdigit():
        await message.answer("⚠️ آیدی وارد شده نامعتبر است. لطفاً یک عدد صحیح وارد کنید:")
        return

    if len(raw_id) > 19 or not raw_id.isdecimal() or int(raw_id) > 2**63 - 1:
        await message.answer("شناسه تلگرام نامعتبر است.")
        return
    target_user_id = await session.scalar(select(User.id).where(User.telegram_id == int(raw_id)))
    profile_text, kb = await render_user_profile(target_user_id, session)

    await state.clear()
    await message.answer(profile_text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_refresh_user:"))
async def refresh_user_profile(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:

    target_user_id = int(callback.data.split(":")[1])
    profile_text, kb = await render_user_profile(target_user_id, session)

    if callback.message:
        await callback.message.edit_text(profile_text, reply_markup=kb, parse_mode="HTML")
    await callback.answer("🔄 اطلاعات به‌روزرسانی شد.")


@router.callback_query(F.data.startswith("admin_toggle_ban:"))
async def toggle_ban_status(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:

    target_user_id = int(callback.data.split(":")[1])

    stmt = select(User).where(User.id == target_user_id).with_for_update().execution_options(populate_existing=True)
    result = await session.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        await callback.answer("❌ کاربر در دیتابیس یافت نشد.", show_alert=True)
        return

    # Toggle ban status
    user.is_banned = not user.is_banned
    await session.commit()

    action_name = "مسدود" if user.is_banned else "رفع مسدودیت"
    await callback.answer(f"کاربر با موفقیت {action_name} شد.", show_alert=True)

    profile_text, kb = await render_user_profile(target_user_id, session)
    if callback.message:
        await callback.message.edit_text(profile_text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_charge_wallet:"))
async def prompt_wallet_charge(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:

    target_user_id = int(callback.data.split(":")[1])
    await state.update_data(charge_target_user_id=target_user_id)
    await state.set_state(AdminWalletChargeState.waiting_for_amount)

    if callback.message:
        await callback.message.reply(
            f"💰 <b>شارژ / کسر موجودی کیف پول کاربر:</b> <code>{target_user_id}</code>\n\n"
            "لطفاً مبلغ مورد نظر را به <b>تومان</b> وارد کنید:\n"
            "• برای افزایش: مثلاً <code>50000</code>\n"
            "• برای کاهش: مثلاً <code>-20000</code>\n\n"
            "برای لغو عملیات دستور /cancel را ارسال کنید.",
            parse_mode="HTML",
        )
    await callback.answer()


@router.message(AdminWalletChargeState.waiting_for_amount, F.text)
async def process_wallet_charge(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:

    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ تغییر موجودی کیف پول لغو شد.")
        return

    raw_amount = (message.text or "").strip().replace(",", "")
    try:
        amount_decimal = Decimal(raw_amount)
        if not amount_decimal.is_finite() or amount_decimal == 0 or amount_decimal.adjusted() >= 14 or amount_decimal.as_tuple().exponent < -4:
            raise InvalidOperation
    except InvalidOperation:
        await message.answer("⚠️ مقدار نامعتبر است. لطفاً فقط عدد صحیح یا اعشاری مجاز وارد کنید:")
        return

    data = await state.get_data()
    target_user_id = data.get("charge_target_user_id")

    if not target_user_id:
        await state.clear()
        await message.answer("❌ نشست منقضی شده است.")
        return

    # Atomic update with row lock
    stmt = select(User).where(User.id == target_user_id).with_for_update().execution_options(populate_existing=True)
    result = await session.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        await state.clear()
        await message.answer("❌ کاربر مورد نظر در دیتابیس یافت نشد.")
        return

    new_balance = user.wallet_balance + amount_decimal
    if new_balance >= Decimal("100000000000000"):
        await message.answer("موجودی از محدوده مجاز بیشتر است.")
        return
    if new_balance < Decimal("0.00"):
        await message.answer(
            f"⚠️ خطا: با این کسر، موجودی منفی می‌شود!\n"
            f"موجودی فعلی: {user.wallet_balance:,.2f} تومان"
        )
        return

    user.wallet_balance = new_balance
    await session.commit()
    await state.clear()

    op_text = "افزایش" if amount_decimal >= 0 else "کاهش"
    await message.answer(
        f"✅ <b>موجودی کیف پول با موفقیت به‌روزرسانی شد.</b>\n\n"
        f"👤 <b>کاربر:</b> <code>{user.id}</code>\n"
        f"🔄 <b>عملیات:</b> {op_text} به میزان {abs(amount_decimal):,.2f} تومان\n"
        f"💵 <b>موجودی جدید:</b> {user.wallet_balance:,.2f} تومان",
        parse_mode="HTML",
    )
