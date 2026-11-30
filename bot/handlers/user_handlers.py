from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Any

from aiogram import F, Router, Bot
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.keyboards.inline import (
    confirm_withdrawal_keyboard,
    get_back_inline_keyboard,
    get_cancel_inline_keyboard,
    payout_method_keyboard,
    wallet_keyboard,
)
from bot.keyboards.reply import get_main_menu_keyboard
from bot.states.user_states import WithdrawalSG
from bot.middlewares.join_lock import CHECK_JOIN_CALLBACK
from core.config import settings
from database.models import User, UserRole, Order, OrderStatus, get_unique_referral_code, WithdrawalRequest, WithdrawalStatus

logger = logging.getLogger(__name__)

router = Router()

# حداقل مبلغ برداشت: ۱,۰۰۰,۰۰۰ تومان
MIN_WITHDRAWAL_AMOUNT = Decimal("1000000")


# ===========================================================================
# /start & Join Check
# ===========================================================================
@router.message(Command("start"))
async def cmd_start(
        message: Message,
        command: CommandObject,
        session: AsyncSession,
        state: FSMContext,
        user: User | None = None,
        new_registration: bool = False,
) -> None:
    """Handle /start, including referral deep-links and account creation."""
    await state.clear()

    if user is None:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()

    is_new_user = new_registration
    if user is None:
        ref_code = await get_unique_referral_code(session)
        user = User(
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            full_name=message.from_user.full_name,
            phone=None,
            role=UserRole.USER,
            is_active=True,
            is_banned=False,
            wallet_balance=Decimal("0"),
            referral_code=ref_code,
        )
        session.add(user)
        await session.flush()
        is_new_user = True

    referrer_arg: str | None = None
    if command.args:
        arg = command.args.strip()
        if arg.startswith("ref_"):
            referrer_arg = arg[4:]
        else:
            referrer_arg = arg

    if (
            referrer_arg
            and is_new_user
            and user.referred_by_id is None
    ):
        if referrer_arg.isdigit():
            referrer_query = select(User.id).where(
                (User.telegram_id == int(referrer_arg)) | (User.referral_code == referrer_arg)
            )
        else:
            referrer_query = select(User.id).where(
                (User.referral_code == referrer_arg) | (User.referral_code == f"ref_{referrer_arg}")
            )

        referrer_result = await session.execute(referrer_query)
        referrer_id = referrer_result.scalar_one_or_none()

        if referrer_id is not None and referrer_id != user.id:
            user.referred_by_id = referrer_id
            await session.flush()

    await session.commit()

    if not is_new_user and referrer_arg:
        await message.answer(
            "این لینک دعوت برای کاربران جدید است؛ حساب شما از قبل وجود دارد."
        )

    is_admin = message.from_user.id in settings.ADMIN_IDS
    if user.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        is_admin = True

    await message.answer(
        "سلام 👋 به فروشگاه ما خوش آمدید!\n"
        "از منوی زیر یکی از گزینه‌ها را انتخاب کنید:",
        reply_markup=get_main_menu_keyboard(is_admin=is_admin),
    )


@router.callback_query(F.data == CHECK_JOIN_CALLBACK)
async def check_join_handler(callback: CallbackQuery) -> None:
    """Handles the 'I have joined' button after passing the middleware check."""
    await callback.answer("✅ عضویت شما تایید شد. با تشکر!", show_alert=True)
    try:
        await callback.message.delete()
    except Exception:
        pass

    is_admin = callback.from_user.id in settings.ADMIN_IDS
    await callback.message.answer(
        "عضویت تایید شد! از منوی زیر یکی از گزینه‌ها را انتخاب کنید:",
        reply_markup=get_main_menu_keyboard(is_admin=is_admin),
    )


# ===========================================================================
# Cancellation flows
# ===========================================================================
@router.message(F.text == "❌ انصراف")
@router.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    is_admin = message.from_user.id in settings.ADMIN_IDS
    await message.answer(
        "عملیات لغو شد.",
        reply_markup=get_main_menu_keyboard(is_admin=is_admin),
    )


@router.callback_query(F.data == "cancel_action")
async def cancel_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("عملیات لغو شد.")
    try:
        await callback.message.delete()
    except Exception:
        pass
    is_admin = callback.from_user.id in settings.ADMIN_IDS
    await callback.message.answer(
        "عملیات لغو شد.",
        reply_markup=get_main_menu_keyboard(is_admin=is_admin),
    )


# ===========================================================================
# Main menu reply keyboard handlers
# ===========================================================================
@router.message(F.text.in_({"👤 حساب کاربری / زیرمجموعه‌گیری", "💼 کیف پول / زیرمجموعهگیری"}))
async def wallet_menu(
        message: Message,
        session: AsyncSession,
        user: User | None = None,
) -> None:
    """Show the wallet / affiliate menu with user profile details."""
    if user is None:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        if user is None:
            await message.answer("حساب شما یافت نشد. لطفاً /start بزنید.")
            return

    # Calculate total successful purchases
    orders_result = await session.execute(
        select(func.count(Order.id)).where(
            Order.user_id == user.id,
            Order.status == OrderStatus.COMPLETED
        )
    )
    total_purchases = orders_result.scalar_one_or_none() or 0

    try:
        bot_info = await message.bot.get_me()
        bot_username = bot_info.username
    except Exception:
        bot_username = "BotUsername"

    ref_identifier = user.referral_code or str(user.telegram_id)
    if not ref_identifier.startswith("ref_"):
        ref_identifier = f"ref_{ref_identifier}"

    referral_link = f"https://t.me/{bot_username}?start={ref_identifier}"

    text = (
        "💼 <b>حساب کاربری / زیرمجموعه‌گیری</b>\n\n"
        f"👤 شناسه کاربری: <code>{user.telegram_id}</code>\n"
        f"💰 موجودی کیف پول: <b>{int(user.wallet_balance):,} تومان</b>\n"
        f"🛍 تعداد خریدهای موفق: <b>{total_purchases}</b>\n\n"
        f"🎁 لینک دعوت اختصاصی شما:\n<code>{referral_link}</code>\n\n"
        "یکی از گزینه‌های زیر را انتخاب کنید:"
    )

    await message.answer(
        text,
        parse_mode="HTML",
        reply_markup=wallet_keyboard(),
    )


# ===========================================================================
# Wallet Callbacks
# ===========================================================================
@router.callback_query(F.data == "wallet_deposit")
async def wallet_deposit(callback: CallbackQuery) -> None:
    await callback.answer()
    await callback.message.answer(
        "💰 افزایش اعتبار\n"
        "برای افزایش موجودی، اطلاع‌رسانی خواهد شد. لطفاً با پشتیبانی در تماس باشید."
    )


@router.callback_query(F.data == "wallet_stats")
async def wallet_stats(
        callback: CallbackQuery,
        session: AsyncSession,
) -> None:
    user_stmt = select(User).where(User.telegram_id == callback.from_user.id)
    user = (await session.execute(user_stmt)).scalar_one_or_none()

    if user is None:
        await callback.answer("حساب شما یافت نشد.", show_alert=True)
        return

    # آمار سطح ۱ (دعوت‌شدگان مستقیم)
    l1_stmt = select(func.count(User.id)).where(User.referred_by_id == user.id)
    l1_count = (await session.execute(l1_stmt)).scalar_one_or_none() or 0

    # آمار سطح ۲ (دعوت‌شدگان غیرمستقیم)
    l2_stmt = select(func.count(User.id)).where(
        User.referred_by_id.in_(
            select(User.id).where(User.referred_by_id == user.id)
        )
    )
    l2_count = (await session.execute(l2_stmt)).scalar_one_or_none() or 0

    total_referrals = l1_count + l2_count

    await callback.answer()
    await callback.message.answer(
        "⚡ <b>آمار و جزئیات زیرمجموعه‌ها</b>\n\n"
        f"🥇 زیرمجموعه سطح اول (۱۵٪ پورسانت): <b>{l1_count} نفر</b>\n"
        f"🥈 زیرمجموعه سطح دوم (۵٪ پورسانت): <b>{l2_count} نفر</b>\n"
        f"👥 مجموع کل زیرمجموعه‌ها: <b>{total_referrals} نفر</b>\n\n"
        f"💳 موجودی فعلی کیف پول: <b>{int(user.wallet_balance):,} تومان</b>\n\n"
        "<i>(پورسانت خریدهای زیرمجموعه‌ها به صورت خودکار به کیف پول شما واریز می‌شود)</i>",
        parse_mode="HTML",
        reply_markup=wallet_keyboard(),
    )


# ===========================================================================
# Wallet: withdraw FSM
# ===========================================================================
@router.callback_query(F.data == "wallet_withdraw")
async def wallet_withdraw_start(
        callback: CallbackQuery,
        session: AsyncSession,
        state: FSMContext,
        user: User | None = None,
) -> None:
    if user is None:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()

    if user is None:
        await callback.answer("حساب شما یافت نشد.", show_alert=True)
        return

    if user.wallet_balance < MIN_WITHDRAWAL_AMOUNT:
        await callback.answer(
            f"موجودی شما کمتر از حداقل برداشت ({int(MIN_WITHDRAWAL_AMOUNT):,} تومان) است.",
            show_alert=True,
        )
        return

    await state.set_state(WithdrawalSG.entering_amount)
    await callback.answer()
    await callback.message.answer(
        "📤 <b>درخواست برداشت درآمد</b>\n\n"
        f"💰 موجودی فعلی شما: <b>{int(user.wallet_balance):,} تومان</b>\n\n"
        f"لطفاً مبلغ موردنظر برای برداشت را به <b>تومان</b> وارد کنید "
        f"(حداقل <b>{int(MIN_WITHDRAWAL_AMOUNT):,} تومان</b>):",
        parse_mode="HTML",
        reply_markup=get_cancel_inline_keyboard(),
    )


@router.message(WithdrawalSG.entering_amount)
async def withdrawal_amount_received(
        message: Message,
        session: AsyncSession,
        state: FSMContext,
        user: User | None = None,
) -> None:
    if user is None:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        if user is None:
            await message.answer("حساب شما یافت نشد. لطفاً /start بزنید.")
            return

    raw = (message.text or "").strip().replace(",", "").replace("،", "")
    try:
        amount = Decimal(raw)
    except Exception:
        await message.answer("مقدار واردشده معتبر نیست. لطفاً یک عدد به تومان وارد کنید:")
        return

    if not amount.is_finite() or amount != amount.to_integral_value() or amount < MIN_WITHDRAWAL_AMOUNT:
        await message.answer(
            f"مبلغ برداشت باید حداقل {int(MIN_WITHDRAWAL_AMOUNT):,} تومان باشد."
        )
        return

    if user.wallet_balance < amount:
        await message.answer("موجودی کیف پول شما برای این مبلغ کافی نیست.")
        return

    await state.update_data(withdrawal_amount=str(amount))
    await state.set_state(WithdrawalSG.selecting_payout_method)
    await message.answer(
        "روش دریافت مبلغ را انتخاب کنید:",
        reply_markup=payout_method_keyboard(),
    )


@router.callback_query(
    WithdrawalSG.selecting_payout_method,
    F.data.in_(["payout_trc20", "payout_sheba"]),
)
async def payout_method_selected(
        callback: CallbackQuery,
        state: FSMContext,
) -> None:
    method = callback.data
    await state.update_data(payout_method=method)
    await callback.answer()

    if method == "payout_trc20":
        await state.set_state(WithdrawalSG.entering_trc20_address)
        await callback.message.answer(
            "لطفاً آدرس TRC20 (شبکه ترون) خود را وارد کنید:",
            reply_markup=get_cancel_inline_keyboard(),
        )
    else:
        await state.set_state(WithdrawalSG.entering_sheba_number)
        await callback.message.answer(
            "لطفاً شماره شبا (IR…) خود را وارد کنید:",
            reply_markup=get_cancel_inline_keyboard(),
        )


@router.message(WithdrawalSG.entering_trc20_address)
async def trc20_address_received(
        message: Message,
        state: FSMContext,
) -> None:
    address = (message.text or "").strip()
    if not re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", address):
        await message.answer("آدرس TRC20 واردشده معتبر نیست. دوباره تلاش کنید:")
        return

    await state.update_data(payout_address=address)
    data = await state.get_data()
    amount = Decimal(data.get("withdrawal_amount", "0"))

    await state.set_state(WithdrawalSG.confirming_withdrawal)
    await message.answer(
        f"تأیید درخواست برداشت:\n\n"
        f"مبلغ: <b>{int(amount):,} تومان</b>\n"
        f"روش: TRC20\n"
        f"آدرس: <code>{address}</code>\n\n"
        "آیا مطمئن هستید؟",
        parse_mode="HTML",
        reply_markup=confirm_withdrawal_keyboard(),
    )


@router.message(WithdrawalSG.entering_sheba_number)
async def sheba_number_received(
        message: Message,
        state: FSMContext,
) -> None:
    sheba = (message.text or "").strip().upper().replace(" ", "")
    if not re.fullmatch(r"IR[0-9]{24}", sheba) or int(sheba[4:] + "1827" + sheba[2:4]) % 97 != 1:
        await message.answer(
            "شماره شبا معتبر نیست (باید با IR شروع شده و ۲۶ کاراکتر باشد):"
        )
        return

    await state.update_data(payout_address=sheba)
    data = await state.get_data()
    amount = Decimal(data.get("withdrawal_amount", "0"))

    await state.set_state(WithdrawalSG.confirming_withdrawal)
    await message.answer(
        f"تأیید درخواست برداشت:\n\n"
        f"مبلغ: <b>{int(amount):,} تومان</b>\n"
        f"روش: شبا\n"
        f"شماره شبا: <code>{sheba}</code>\n\n"
        "آیا مطمئن هستید؟",
        parse_mode="HTML",
        reply_markup=confirm_withdrawal_keyboard(),
    )


@router.callback_query(
    WithdrawalSG.confirming_withdrawal,
    F.data.in_(["confirm_withdraw", "cancel_withdraw"]),
)
async def withdrawal_confirm(
        callback: CallbackQuery,
        session: AsyncSession,
        state: FSMContext,
) -> None:
    if callback.data == "cancel_withdraw":
        await state.clear()
        await callback.answer("درخواست لغو شد.")
        await callback.message.answer(
            "درخواست برداشت لغو شد.",
            reply_markup=get_main_menu_keyboard(
                is_admin=callback.from_user.id in settings.ADMIN_IDS
            ),
        )
        return

    data = await state.get_data()
    amount_str = data.get("withdrawal_amount", "0")
    method = data.get("payout_method", "")
    address = data.get("payout_address", "")

    try:
        amount = Decimal(amount_str)
    except Exception:
        amount = Decimal("0")

    if not amount.is_finite() or amount <= 0:
        await callback.answer("❌ مبلغ نامعتبر است.", show_alert=True)
        await state.clear()
        return

    # قفل کردن سطر کاربر در دیتابیس برای جلوگیری از Race Condition
    stmt = (
        select(User)
        .where(User.telegram_id == callback.from_user.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    user = (await session.execute(stmt)).scalar_one_or_none()

    if not user:
        await callback.answer("❌ کاربر یافت نشد.", show_alert=True)
        await state.clear()
        return

    # بررسی مجدد موجودی کیف پول
    if user.wallet_balance < amount:
        await callback.answer("❌ موجودی کیف پول شما کافی نیست.", show_alert=True)
        await state.clear()
        return

    try:
        # کسر موجودی از کیف پول کاربر
        user.wallet_balance -= amount

        # ثبت درخواست برداشت در دیتابیس
        withdrawal_req = WithdrawalRequest(
            user_id=user.id,
            amount=amount,
            payout_method=method,
            payout_address=address,
            status=WithdrawalStatus.PENDING,
        )
        session.add(withdrawal_req)

        await session.commit()
    except Exception as e:
        await session.rollback()
        logger.error(f"خطا در ثبت درخواست برداشت: {e}")
        await callback.answer("❌ خطای سیستمی در ثبت درخواست.", show_alert=True)
        await state.clear()
        return

    await state.clear()
    await callback.answer("✅ درخواست ثبت شد.")

    method_title = "TRC20 (ترون)" if method == "payout_trc20" else "شماره شبا"

    await callback.message.answer(
        f"✅ <b>درخواست برداشت شما با موفقیت ثبت شد!</b>\n\n"
        f"🆔 <b>کد پیگیری درخواست:</b> <code>{withdrawal_req.id}</code>\n"
        f"💰 <b>مبلغ:</b> <b>{int(amount):,} تومان</b>\n"
        f"💳 <b>روش تسویه:</b> {method_title}\n"
        f"📍 <b>مقصد:</b> <code>{address}</code>\n\n"
        f"🔹 مبلغ از کیف پول شما کسر گردید و پس از بررسی ادمین، واریز انجام خواهد شد.",
        parse_mode="HTML",
        reply_markup=get_main_menu_keyboard(
            is_admin=callback.from_user.id in settings.ADMIN_IDS
        ),
    )


@router.callback_query(F.data.in_({"back_to_main", "goto:main_menu"}))
async def back_to_main(
        callback: CallbackQuery,
        state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass
    is_admin = callback.from_user.id in settings.ADMIN_IDS
    await callback.message.answer(
        "منوی اصلی:",
        reply_markup=get_main_menu_keyboard(is_admin=is_admin),
    )