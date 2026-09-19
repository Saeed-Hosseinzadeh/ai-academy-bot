from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from database.models import Order, User

logger = logging.getLogger(__name__)

router = Router()


class AdminUserSearchState(StatesGroup):
    waiting_for_user_id = State()


class AdminWalletChargeState(StatesGroup):
    waiting_for_amount = State()


def is_admin(user_id: int) -> bool:
    return user_id in getattr(settings, "ADMIN_IDS", [])


def get_user_management_kb(user_id: int, is_banned: bool) -> InlineKeyboardMarkup:
    ban_action_text = "🟢 رفع مسدودیت" if is_banned else "🚫 مسدودسازی کاربر"
    return InlineKeyboardMarkup(
        inline_keyboard=[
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
    orders_count_stmt = select(func.count(Order.id)).where(
        Order.user_id == user_id,
        Order.status == "PAID",
    )
    orders_count_res = await session.execute(orders_count_stmt)
    successful_orders_count = orders_count_res.scalar_one() or 0

    ban_status_text = "⛔️ مسدود شده" if user.is_banned else "✅ فعال"
    profile_text = (
        f"👤 <b>اطلاعات کاربر</b> <code>{user.id}</code>\n\n"
        f"🔖 <b>نام کامل:</b> {user.full_name or 'ثبت نشده'}\n"
        f"🏷 <b>نام کاربری:</b> @{user.username or 'ندارد'}\n"
        f"💵 <b>موجودی کیف پول:</b> {user.wallet_balance:,.2f} تومان\n"
        f"📦 <b>تعداد خریدهای موفق:</b> {successful_orders_count}\n"
        f"🚦 <b>وضعیت حساب:</b> {ban_status_text}\n"
        f"📅 <b>تاریخ عضویت:</b> {user.created_at.strftime('%Y-%m-%d %H:%M UTC')}"
    )

    kb = get_user_management_kb(user.id, user.is_banned)
    return profile_text, kb


@router.message(F.text == "/manage_user")
async def start_user_lookup(message: Message, state: FSMContext) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return

    await state.set_state(AdminUserSearchState.waiting_for_user_id)
    await message.answer(
        "🔍 لطفاً <b>آیدی عددی تلگرام (Numeric Telegram ID)</b> کاربر را وارد کنید:\n"
        "جهت لغو دستور /cancel را ارسال کنید.",
        parse_mode="HTML",
    )


@router.message(AdminUserSearchState.waiting_for_user_id, F.text)
async def process_user_id_search(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return

    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ عملیات جستجوی کاربر لغو شد.")
        return

    raw_id = (message.text or "").strip()
    if not raw_id.isdigit():
        await message.answer("⚠️ آیدی وارد شده نامعتبر است. لطفاً یک عدد صحیح وارد کنید:")
        return

    target_user_id = int(raw_id)
    profile_text, kb = await render_user_profile(target_user_id, session)

    await state.clear()
    await message.answer(profile_text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_refresh_user:"))
async def refresh_user_profile(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("⛔ عدم دسترسی.", show_alert=True)
        return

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
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("⛔ عدم دسترسی.", show_alert=True)
        return

    target_user_id = int(callback.data.split(":")[1])

    stmt = select(User).where(User.id == target_user_id).with_for_update()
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
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("⛔ عدم دسترسی.", show_alert=True)
        return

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
    if not message.from_user or not is_admin(message.from_user.id):
        return

    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ تغییر موجودی کیف پول لغو شد.")
        return

    raw_amount = (message.text or "").strip().replace(",", "")
    try:
        amount_decimal = Decimal(raw_amount)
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
    stmt = select(User).where(User.id == target_user_id).with_for_update()
    result = await session.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        await state.clear()
        await message.answer("❌ کاربر مورد نظر در دیتابیس یافت نشد.")
        return

    new_balance = user.wallet_balance + amount_decimal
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
