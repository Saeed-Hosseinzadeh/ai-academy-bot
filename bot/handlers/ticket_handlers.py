# ===========================================================================
# bot/handlers/ticket_handlers.py
# ---------------------------------------------------------------------------
# Support tickets + consultation lead generation.
#
# Flows:
#   1) New support ticket (user)        -> TicketSG   (subject -> description -> confirm)
#   2) Admin reply to a ticket          -> AdminTicketReplySG (reply text) -> user notified
#   3) Consultation / lead capture      -> LeadFormSG (full_name -> phone -> topic -> time)
#
# Depends on the shared FSM state groups in bot/states/user_states.py and the
# shared keyboards in bot/keyboards/inline.py.
# ===========================================================================

from __future__ import annotations

from html import escape
import logging
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.config import settings
from database.models import (
    ConsultationLead,
    LeadStatus,
    Ticket,
    TicketReply,
    TicketStatus,
    User,
)
from bot.keyboards.inline import get_cancel_inline_keyboard
from bot.states.user_states import LeadFormSG, TicketSG

logger = logging.getLogger(__name__)

router = Router()

# Iranian mobile : 09XXXXXXXXX  (11 digits starting with 09)
PHONE_RE = re.compile(r"^(?:0|98|\+98)?9\d{9}$")


def _normalize_phone(raw: str) -> str:
    """Return the phone in local form (09XXXXXXXXX) or raise on invalid input."""
    digits = re.sub(r"[\s\-\(\)]", "", raw)
    if digits.startswith("+98"):
        digits = "0" + digits[3:]
    elif digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    if not PHONE_RE.match(digits):
        raise ValueError("invalid_phone")
    return digits


# ---------------------------------------------------------------------------
# Admin-only FSM: replying to a ticket.
# (Admin flows are not part of user_states.py, so we define them here.)
# ---------------------------------------------------------------------------
class AdminTicketReplySG(StatesGroup):
    waiting_for_reply_text = State()


# ---------------------------------------------------------------------------
# Generic cancellation (used by every FSM via keyboards.get_cancel_inline_keyboard)
# ---------------------------------------------------------------------------
@router.callback_query(F.data == "cancel_action")
async def cancel_action(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = "❌ فرآیند لغو شد."
    if callback.message:
        try:
            await callback.message.edit_text(text)
        except TelegramAPIError:
            await callback.message.answer(text)
    await callback.answer("لغو شد.")


# ===========================================================================
# 1) USER SUPPORT TICKET  (TicketSG)
# ===========================================================================

def _ticket_user_frame(db_user: User | None, tg_id: int) -> str:
    if db_user is not None:
        return (
            f"👤 <b>کاربر:</b> {escape(db_user.full_name or '—')} "
            f"(<code>{db_user.telegram_id}</code>)\n"
            f"🏷 <b>آیدی:</b> @{db_user.username or 'ندارد'}\n"
            f"📞 <b>موبایل:</b> {db_user.phone or '—'}"
        )
    return f"👤 <b>کاربر:</b> <code>{tg_id}</code>"


@router.message(F.text == "🎫 پشتیبانی / تیکت")
@router.callback_query(F.data == "user_create_ticket")
async def start_ticket_creation(event: Message | CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(TicketSG.entering_subject)
    text = (
        "📝 <b>ثبت تیکت پشتیبانی جدید</b>\n\n"
        "لطفاً <b>موضوع تیکت</b> خود را ارسال کنید "
        "(بین ۳ تا ۱۰۰ کاراکتر):"
    )
    keyboard = get_cancel_inline_keyboard("cancel_action")
    if isinstance(event, Message):
        await event.answer(text, reply_markup=keyboard)
    else:
        if event.message:
            await event.message.edit_text(text, reply_markup=keyboard)
        await event.answer()


@router.message(TicketSG.entering_subject, F.text)
async def process_ticket_subject(message: Message, state: FSMContext) -> None:
    subject = (message.text or "").strip()
    if len(subject) < 3 or len(subject) > 100:
        await message.answer(
            "⚠️ موضوع تیکت باید بین ۳ تا ۱۰۰ کاراکتر باشد. لطفاً دوباره ارسال کنید:",
            reply_markup=get_cancel_inline_keyboard("cancel_action"),
        )
        return

    await state.update_data(ticket_subject=subject)
    await state.set_state(TicketSG.entering_description)
    await message.answer(
        f"📌 <b>موضوع:</b> {escape(subject)}\n\n"
        "حالا لطفاً <b>متن کامل پیام یا مشکل خود</b> را ارسال کنید "
        "(متن، عکس، فایل یا مستند):",
        reply_markup=get_cancel_inline_keyboard("cancel_action"),
    )


@router.message(TicketSG.entering_description)
async def process_ticket_description(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    """Accept text OR any media as the ticket body, persist, notify admins."""
    if not message.from_user:
        return

    user_text = message.text or message.caption or "[پیام بدون متن / ضمیمه]"
    data = await state.get_data()
    subject = data.get("ticket_subject", "بدون موضوع")

    # Resolve the DB user row by telegram_id (Ticket.user_id == users.id, the PK).
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    db_user = result.scalar_one_or_none()
    user_id = db_user.id if db_user else None

    ticket = Ticket(
        subject=subject,
        status=TicketStatus.OPEN,
        priority=0,
        user_id=user_id,
    )
    session.add(ticket)
    await session.flush()

    reply = TicketReply(
        ticket_id=ticket.id,
        body=user_text,
        is_staff=False,
        author_id=user_id,
    )
    session.add(reply)
    await session.commit()
    await session.refresh(ticket, attribute_names=["id"])

    await state.clear()
    await message.answer(
        f"✅ تیکت شما با شناسه <code>#{ticket.id}</code> ثبت و به تیم پشتیبانی ارسال شد.\n"
        "به زودی پاسخ را از همینجا دریافت خواهید کرد.",
    )

    admin_text = (
        f"📩 <b>تیکت پشتیبانی جدید</b> <code>#{ticket.id}</code>\n\n"
        f"{_ticket_user_frame(db_user, message.from_user.id)}\n"
        f"📌 <b>موضوع:</b> {escape(ticket.subject)}\n"
        f"💬 <b>متن پیام:</b>\n{escape(user_text)}"
    )
    admin_kb = _admin_reply_kb(ticket.id)

    # Forward the original media to each admin, or send plain text.
    for admin_id in settings.ADMIN_IDS:
        try:
            if message.content_type == "text":
                await bot.send_message(admin_id, admin_text, reply_markup=admin_kb)
            else:
                sent = await message.copy_to(chat_id=admin_id, caption=admin_text)
                await bot.edit_message_reply_markup(
                    chat_id=admin_id,
                    message_id=sent.message_id,
                    reply_markup=admin_kb,
                )
        except TelegramAPIError as exc:
            logger.warning("Failed to notify admin %s about ticket #%s: %s",
                           admin_id, ticket.id, exc)


def _admin_reply_kb(ticket_id: int) -> InlineKeyboardMarkup:
    builder = __import__("aiogram.utils.keyboard", fromlist=["InlineKeyboardBuilder"])
    kb = builder.InlineKeyboardBuilder()
    kb.button(text="✍️ پاسخ به تیکت", callback_data=f"admin_reply_ticket:{ticket_id}")
    kb.adjust(1)
    return kb.as_markup()


# ===========================================================================
# 2) ADMIN REPLY TO TICKET  (AdminTicketReplySG)
# ===========================================================================

@router.callback_query(F.data.startswith("admin_reply_ticket:"))
async def admin_reply_button(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if not callback.from_user:
        return
    if callback.from_user.id not in settings.ADMIN_IDS:
        await callback.answer("⛔ دسترسی غیرمجاز.", show_alert=True)
        return

    raw = callback.data.split(":", 1)
    if len(raw) != 2 or not raw[1].isdigit():
        await callback.answer("❌ داده تیکت نامعتبر است.", show_alert=True)
        return
    ticket_id = int(raw[1])

    result = await session.execute(
        select(Ticket).where(Ticket.id == ticket_id).options(selectinload(Ticket.user))
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        await callback.answer("❌ تیکت یافت نشد.", show_alert=True)
        return

    await state.set_state(AdminTicketReplySG.waiting_for_reply_text)
    await state.update_data(
        reply_ticket_id=ticket.id,
        reply_ticket_user_tg_id=ticket.user.telegram_id if ticket.user else None,
    )

    if callback.message:
        await callback.message.reply(
            f"✍️ لطفاً متن پاسخ به تیکت <code>#{ticket.id}</code> را ارسال کنید:\n"
            "برای لغو، دستور /cancel یا دکمه انصراف را بزنید.",
            reply_markup=get_cancel_inline_keyboard("cancel_action"),
        )
    await callback.answer()


@router.message(AdminTicketReplySG.waiting_for_reply_text)
async def process_admin_reply_submission(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    if not message.from_user or message.from_user.id not in settings.ADMIN_IDS:
        await state.clear()
        return

    if message.text and message.text.strip() == "/cancel":
        await state.clear()
        await message.answer("❌ پاسخدهی به تیکت لغو شد.")
        return

    data = await state.get_data()
    ticket_id = data.get("reply_ticket_id")
    target_tg_id = data.get("reply_ticket_user_tg_id")
    if not ticket_id:
        await state.clear()
        await message.answer("❌ نشست منقضی شده است.")
        return

    reply_content = (message.text or message.caption or "").strip()
    if not reply_content:
        await message.answer("⚠️ متن پاسخ خالی است. لطفاً دوباره ارسال کنید:")
        return

    # Persist the reply and flip the ticket to RESOLVED.
    result = await session.execute(
        select(Ticket).where(Ticket.id == ticket_id).options(selectinload(Ticket.user))
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        await state.clear()
        await message.answer("❌ تیکت در دیتابیس یافت نشد.")
        return

    author_id = None
    author_res = await session.execute(
        select(User.id).where(User.telegram_id == message.from_user.id)
    )
    author_id = author_res.scalar_one_or_none()

    ticket.status = TicketStatus.RESOLVED
    session.add(TicketReply(
        ticket_id=ticket.id,
        body=reply_content,
        is_staff=True,
        author_id=author_id,
    ))
    await session.commit()

    user_notice = (
        f"📬 <b>پاسخ پشتیبانی به تیکت #{ticket.id}</b>\n\n"
        f"📌 <b>موضوع:</b> {escape(ticket.subject)}\n"
        f"💬 <b>پاسخ:</b>\n\n{escape(reply_content)}"
    )

    # Notify the user; the resolve stays in DB even if the message fails.
    if target_tg_id:
        try:
            await bot.send_message(target_tg_id, user_notice)
            await message.answer(
                f"✅ پاسخ ثبت شد و برای کاربر <code>{target_tg_id}</code> ارسال گردید."
            )
        except TelegramAPIError as exc:
            logger.error("Failed to send reply to user %s: %s", target_tg_id, exc)
            await message.answer(
                f"⚠️ پاسخ در دیتابیس (وضعیت RESOLVED) ثبت شد اما ارسال به کاربر ناموفق بود."
            )
    else:
        await message.answer("⚠️ کاربر این تیکت یافت نشد (شاید حذف شده باشد).")

    await state.clear()


# ===========================================================================
# 3) CONSULTATION / LEAD GENERATION  (LeadFormSG)
# ===========================================================================

def _lead_summary(data: dict) -> str:
    extra = ''.join(f'\n{escape(q)}: {escape(a)}' for q, a in zip(data.get('lead_prompts', []), data.get('lead_answers', [])))
    return (
        f"👤 <b>نام کامل:</b> {escape(data.get('lead_full_name', '—'))}\n"
        f"📞 <b>شماره تماس:</b> {escape(data.get('lead_phone', '—'))}\n"
        f"💼 <b>موضوع / نیاز:</b> {escape(data.get('lead_topic', '—'))}\n"
        f"🕐 <b>زمان پیشنهادی:</b> {escape(data.get('lead_time', '—'))}{extra}"
    )


@router.message(F.text == "📝 مشاوره تخصصی")
@router.callback_query(F.data == "user_start_consultation")
async def start_lead_form(event: Message | CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(LeadFormSG.entering_full_name)
    text = (
        "💼 <b>درخواست مشاوره رایگان</b>\n\n"
        "برای هماهنگی مشاوره، ۴ مرحله کوتاه را پر کنید.\n\n"
        "➖ مرحله ۱ از ۴ — <b>نام و نام خانوادگی</b> خود را ارسال کنید:"
    )
    keyboard = get_cancel_inline_keyboard("cancel_action")
    if isinstance(event, Message):
        await event.answer(text, reply_markup=keyboard)
    else:
        if event.message:
            await event.message.edit_text(text, reply_markup=keyboard)
        await event.answer()


@router.message(LeadFormSG.entering_full_name, F.text)
async def lead_full_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 3 or len(name) > 256:
        await message.answer(
            "⚠️ نام باید بین ۳ تا ۲۵۶ کاراکتر باشد. لطفاً دوباره ارسال کنید:",
            reply_markup=get_cancel_inline_keyboard("cancel_action"),
        )
        return
    await state.update_data(lead_full_name=name)
    await state.set_state(LeadFormSG.entering_phone_number)
    await message.answer(
        "➖ مرحله ۲ از ۴ — <b>شماره تماس</b> خود را ارسال کنید\n"
        "(مثلاً 09121234567) یا از دکمه «اشتراک گذاری شماره تماس» استفاده کنید:",
        reply_markup=get_cancel_inline_keyboard("cancel_action"),
    )


@router.message(LeadFormSG.entering_phone_number, F.contact)
async def lead_phone_contact(message: Message, state: FSMContext) -> None:
    if not message.contact or not message.contact.phone_number:
        await message.answer("⚠️ شماره دریافت نشد. دوباره تلاش کنید.")
        return
    try:
        phone = _normalize_phone(message.contact.phone_number)
    except ValueError:
        await message.answer("⚠️ قالب شماره نامعتبر است. لطفاً دوباره ارسال کنید:")
        return
    await state.update_data(lead_phone=phone)
    await state.set_state(LeadFormSG.entering_work_or_goal)
    await message.answer(
        "➖ مرحله ۳ از ۴ — <b>موضوع مشاوره / نیاز</b> خود را بنویسید\n"
        "(مثلاً: مشاوره برای مسیر یادگیری، بازاریابی سایت فروشگاهی، تحلیل داده):",
        reply_markup=get_cancel_inline_keyboard("cancel_action"),
    )


@router.message(LeadFormSG.entering_phone_number)
async def lead_phone_text(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("⚠️ لطفاً شماره را بهصورت متنی یا با دکمه اشتراکگذاری ارسال کنید:")
        return
    try:
        phone = _normalize_phone(text)
    except ValueError:
        await message.answer(
            "⚠️ شماره معتبر نیست. لطفاً شماره ایرانی (مثل 09121234567) را ارسال کنید:",
            reply_markup=get_cancel_inline_keyboard("cancel_action"),
        )
        return
    await state.update_data(lead_phone=phone)
    await state.set_state(LeadFormSG.entering_work_or_goal)
    await message.answer(
        "➖ مرحله ۳ از ۴ — <b>موضوع مشاوره / نیاز</b> خود را بنویسید:",
        reply_markup=get_cancel_inline_keyboard("cancel_action"),
    )


@router.message(LeadFormSG.entering_work_or_goal, F.text)
async def lead_topic(message: Message, state: FSMContext, session: AsyncSession) -> None:
    topic = (message.text or "").strip()
    if len(topic) < 3 or len(topic) > 256:
        await message.answer(
            "⚠️ موضوع باید بین ۳ تا ۲۵۶ کاراکتر باشد. لطفاً دوباره ارسال کنید:",
            reply_markup=get_cancel_inline_keyboard("cancel_action"),
        )
        return
    from bot.handlers.lead_questions import begin
    await state.update_data(lead_topic=topic)
    if not await begin(message, state, session, topic):
        await prompt_lead_time(message, state)


async def prompt_lead_time(message, state):
    await state.set_state(LeadFormSG.entering_preferred_time)
    await message.answer(
        "➖ مرحله ۴ از ۴ — <b>زمان مناسب</b> برای تماس را بگویید (اختیاری)\n"
        "یا «رد شدن» را بزنید:",
        reply_markup=_skip_time_kb(),
    )


@router.callback_query(LeadFormSG.entering_preferred_time, F.data == "lead_skip_time")
async def lead_skip_time(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(lead_time="—")
    await state.set_state(LeadFormSG.confirming_submission)
    data = await state.get_data()
    text = (
        "📋 <b>بررسی اطلاعات</b>\n\n"
        f"{_lead_summary(data)}\n\n"
        "آیا اطلاعات صحیح است؟"
    )
    if callback.message:
        await callback.message.edit_text(text, reply_markup=_lead_confirm_kb())
    await callback.answer()


@router.message(LeadFormSG.entering_preferred_time)
async def lead_preferred_time(message: Message, state: FSMContext) -> None:
    value = (message.text or message.caption or "—").strip()
    if len(value) > 256:
        value = value[:256]
    await state.update_data(lead_time=value)
    await state.set_state(LeadFormSG.confirming_submission)
    data = await state.get_data()
    await message.answer(
        f"📋 <b>بررسی اطلاعات</b>\n\n{_lead_summary(data)}\n\nآیا اطلاعات صحیح است؟",
        reply_markup=_lead_confirm_kb(),
    )


@router.callback_query(LeadFormSG.confirming_submission, F.data == "lead_confirm")
async def lead_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    if not callback.from_user:
        return
    data = await state.get_data()

    # Attach to the DB user when they are known.
    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    db_user = result.scalar_one_or_none()
    user_id = db_user.id if db_user else None

    lead = ConsultationLead(
        full_name=data.get("lead_full_name", ""),
        phone=data.get("lead_phone"),
        topic=data.get("lead_topic"),
        notes="\n".join([data.get("lead_time") or "—", *[f"{q}: {a}" for q, a in zip(data.get("lead_prompts", []), data.get("lead_answers", []))]]),
        status=LeadStatus.NEW,
        user_id=user_id,
    )
    session.add(lead)
    await session.commit()
    await session.refresh(lead, attribute_names=["id"])

    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            f"✅ <b>درخواست شما ثبت شد.</b>\n"
            f"کد پیگیری: <code>LD-{lead.id}</code>\n"
            "بهزودی کارشناسان ما با شما تماس خواهند گرفت."
        )
    await callback.answer("ثبت شد ✔")

    admin_text = (
        f"💼 <b>لید مشاوره جدید</b> <code>LD-{lead.id}</code>\n\n"
        f"{_lead_summary(data)}\n"
        f"\nِاز تلگرام: " + (f"@{db_user.username}" if db_user and db_user.username else f"<code>{callback.from_user.id}</code>")
    )
    for admin_id in settings.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, admin_text)
        except TelegramAPIError as exc:
            logger.warning("Failed to notify admin %s about lead #%s: %s",
                           admin_id, lead.id, exc)


@router.callback_query(F.data == "lead_edit")
async def lead_edit(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(LeadFormSG.entering_full_name)
    if callback.message:
        await callback.message.edit_text(
            "✏️ مرحله ۱ از ۴ — نام و نام خانوادگی را دوباره ارسال کنید:",
            reply_markup=get_cancel_inline_keyboard("cancel_action"),
        )
    await callback.answer()


def _skip_time_kb() -> InlineKeyboardMarkup:
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    kb = InlineKeyboardBuilder()
    kb.button(text="⏭ رد شدن", callback_data="lead_skip_time")
    kb.adjust(1)
    return kb.as_markup()


def _lead_confirm_kb() -> InlineKeyboardMarkup:
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ تأیید و ثبت", callback_data="lead_confirm")
    kb.button(text="✏️ ویرایش", callback_data="lead_edit")
    kb.button(text="❌ انصراف", callback_data="cancel_action")
    kb.adjust(1, 1, 1)
    return kb.as_markup()
