from __future__ import annotations

import logging
import re

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.inline import get_products_kb
from bot.keyboards.reply import get_main_menu
from bot.states.user_states import ConsultationForm
from database.models import (
    ConsultationLead,
    Invoice,
    InvoiceStatus,
    LeadStatus,
    Product,
    User,
)

logger = logging.getLogger(__name__)
router = Router()

PHONE_RE = re.compile(r"^[0-9+()\-\s]{7,20}$")
MAX_CONSULTATION_TYPE_LEN = 100
MAX_CONSULTATION_NOTE_LEN = 4000


async def _safe_commit(session: AsyncSession) -> bool:
    try:
        await session.commit()
        return True
    except Exception:
        await session.rollback()
        logger.exception("Database commit failed in user_handlers")
        return False


async def _get_or_create_user(
    session: AsyncSession,
    telegram_id: int,
    full_name: str,
    username: str | None,
    referral_code: str,
    referred_by: int | None = None,
) -> User:
    user = await session.scalar(select(User).where(User.telegram_id == telegram_id))
    if user is not None:
        changed = False
        if user.full_name != full_name:
            user.full_name = full_name
            changed = True
        if user.username != username:
            user.username = username
            changed = True
        if changed:
            await _safe_commit(session)
        return user

    user = User(
        telegram_id=telegram_id,
        full_name=full_name,
        username=username,
        referral_code=referral_code,
        referred_by=referred_by,
    )
    session.add(user)

    try:
        await session.commit()
        await session.refresh(user)
        return user
    except IntegrityError:
        await session.rollback()
        user = await session.scalar(select(User).where(User.telegram_id == telegram_id))
        if user is None:
            raise
        return user


def _clean_text(value: str | None) -> str:
    return (value or "").strip()


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    await state.clear()

    if message.from_user is None:
        await message.answer("کاربر نامعتبر است.")
        return

    telegram_id = message.from_user.id
    referral_input = _clean_text(command.args)

    referred_by_id: int | None = None
    if referral_input.startswith("ref_"):
        try:
            ref_id = int(referral_input.removeprefix("ref_"))
            if ref_id != telegram_id:
                ref_exists = await session.scalar(
                    select(User.id).where(User.telegram_id == ref_id)
                )
                if ref_exists is not None:
                    referred_by_id = ref_id
        except ValueError:
            referred_by_id = None

    await _get_or_create_user(
        session=session,
        telegram_id=telegram_id,
        full_name=_clean_text(message.from_user.full_name),
        username=message.from_user.username,
        referral_code=f"ref_{telegram_id}",
        referred_by=referred_by_id,
    )

    await message.answer(
        "خوش آمدید! حساب کاربری شما آماده است.",
        reply_markup=get_main_menu(),
    )


# پشتیبانی همزمان از تمام عناوین متداول دکمه محصولات
@router.message(F.text.in_({"📚 محصولات و دوره‌ها", "🛒 محصولات و لایسنس‌ها", "محصولات"}))
async def show_products(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    await state.clear()

    result = await session.execute(
        select(Product).where(Product.is_active.is_(True))
    )
    products = result.scalars().all()

    if not products:
        await message.answer("در حال حاضر هیچ محصول فعالی موجود نیست.")
        return

    await message.answer(
        "لطفا محصول مورد نظر خود را انتخاب کنید:",
        reply_markup=get_products_kb(products),
    )


# استعلام وضعیت آخرین فاکتور کاربر
@router.message(F.text.in_({"🔍 پیگیری پرداخت", "پیگیری پرداخت"}))
async def check_user_payments(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    await state.clear()

    if message.from_user is None:
        return

    stmt = (
        select(Invoice, Product)
        .join(Product, Invoice.product_id == Product.id)
        .where(Invoice.telegram_id == message.from_user.id)
        .order_by(Invoice.created_at.desc())
        .limit(1)
    )
    result = (await session.execute(stmt)).first()

    if not result:
        await message.answer("شما هیچ فاکتور یا پرداختی در سیستم ندارید.")
        return

    invoice, product = result

    if invoice.status == InvoiceStatus.PAID.value:
        await message.answer(
            f"✅ <b>آخرین پرداخت شما موفق بوده است.</b>\n\n"
            f"📦 محصول: {product.name}\n"
            f"🧾 شماره فاکتور: <code>#{invoice.id}</code>\n"
            f"🔑 لایسنس/دسترسی شما فعال است.",
            parse_mode="HTML",
        )
    elif invoice.status == InvoiceStatus.PENDING.value:
        await message.answer(
            f"⏳ <b>شما یک فاکتور معلق دارید:</b>\n\n"
            f"📦 محصول: {product.name}\n"
            f"🧾 شماره فاکتور: <code>#{invoice.id}</code>\n\n"
            f"در صورتی که مبلغ از حساب شما کسر شده اما سفارش ثبت نشده، تا ۲۰ دقیقه آینده به‌صورت خودکار توسط بانک/شبکه استرداد داده می‌شود.",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            f"ℹ️ آخرین فاکتور شما (<code>#{invoice.id}</code>) در وضعیت <b>{invoice.status}</b> قرار دارد."
        )


@router.message(F.text.in_({"🔗 لینک دعوت من", "لینک دعوت"}))
async def show_referral(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    await state.clear()

    if message.from_user is None:
        await message.answer("کاربر نامعتبر است.")
        return

    user = await session.scalar(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    if user is None:
        user = await _get_or_create_user(
            session=session,
            telegram_id=message.from_user.id,
            full_name=_clean_text(message.from_user.full_name),
            username=message.from_user.username,
            referral_code=f"ref_{message.from_user.id}",
        )

    bot_username = (await message.bot.get_me()).username
    ref_link = f"https://t.me/{bot_username}?start={user.referral_code}"

    await message.answer(
        f"لینک دعوت اختصاصی شما:\n\n<code>{ref_link}</code>"
    )


@router.message(F.text.in_({"لغو", "❌ لغو", "/cancel"}))
async def cancel_consultation(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "فرآیند فعلی لغو شد.",
        reply_markup=get_main_menu(),
    )


# پشتیبانی همزمان از تمام عناوین متداول دکمه مشاوره
@router.message(F.text.in_({"🎓 درخواست مشاوره", "📞 ثبت درخواست مشاوره", "درخواست مشاوره"}))
async def start_consultation(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(ConsultationForm.phone_number)
    await message.answer(
        "لطفا شماره تماس خود را وارد کنید:\n"
        "در هر مرحله می‌توانید با ارسال «لغو» فرآیند را متوقف کنید."
    )


@router.message(ConsultationForm.phone_number)
async def process_consultation_phone(message: Message, state: FSMContext) -> None:
    phone = _clean_text(message.text)
    if not phone or len(phone) > 20 or not PHONE_RE.fullmatch(phone):
        await message.answer(
            "شماره تماس نامعتبر است. لطفا یک شماره معتبر وارد کنید."
        )
        return

    await state.update_data(phone_number=phone)
    await state.set_state(ConsultationForm.consultation_type)

    await message.answer(
        "لطفا موضوع مشاوره خود را مشخص کنید "
        "(مثلا: مشاوره هوش مصنوعی، ساخت ربات، پروژه‌های سفارشی):"
    )


@router.message(ConsultationForm.consultation_type)
async def process_consultation_type(message: Message, state: FSMContext) -> None:
    consultation_type = _clean_text(message.text)
    if not consultation_type:
        await message.answer("موضوع مشاوره نمی‌تواند خالی باشد.")
        return

    if len(consultation_type) > MAX_CONSULTATION_TYPE_LEN:
        await message.answer("موضوع مشاوره بیش از حد طولانی است. کوتاه‌تر بنویسید.")
        return

    await state.update_data(consultation_type=consultation_type)
    await state.set_state(ConsultationForm.custom_answers)

    await message.answer("توضیحات تکمیلی یا سوالات خود را بنویسید:")


@router.message(ConsultationForm.custom_answers)
async def process_consultation_answers(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if message.from_user is None:
        await message.answer("کاربر نامعتبر است.")
        return

    answers_text = _clean_text(message.text)
    if not answers_text:
        await message.answer("متن توضیحات نمی‌تواند خالی باشد.")
        return

    if len(answers_text) > MAX_CONSULTATION_NOTE_LEN:
        await message.answer("متن شما خیلی طولانی است. لطفا خلاصه‌تر بنویسید.")
        return

    user_data = await state.get_data()
    phone_number = _clean_text(user_data.get("phone_number"))
    consultation_type = _clean_text(user_data.get("consultation_type"))

    if not phone_number or not consultation_type:
        await state.clear()
        await message.answer(
            "اطلاعات فرم ناقص شده است. لطفا درخواست مشاوره را دوباره شروع کنید.",
            reply_markup=get_main_menu(),
        )
        return

    new_lead = ConsultationLead(
        telegram_id=message.from_user.id,
        phone_number=phone_number,
        consultation_type=consultation_type,
        user_answers={"note": answers_text},
        status=LeadStatus.PENDING_ADMIN.value,
    )

    session.add(new_lead)
    if not await _safe_commit(session):
        await message.answer(
            "ثبت درخواست با خطا مواجه شد. لطفا کمی بعد دوباره تلاش کنید."
        )
        return

    await state.clear()

    await message.answer(
        "✅ درخواست مشاوره شما با موفقیت ثبت شد. "
        "کارشناسان آکادمی به‌زودی با شما تماس خواهند گرفت.",
        reply_markup=get_main_menu(),
    )