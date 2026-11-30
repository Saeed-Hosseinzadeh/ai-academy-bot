"""
admin_broadcast.py
------------------
Admin broadcast handler for sending persistent, resumable messages to all active users.
"""

import asyncio
import logging
from typing import Union

from aiogram import Bot, F, Router
from aiogram.enums import ContentType
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.filters.admin_filter import IsAdmin
from database.models import BroadcastJob, BroadcastStatus, User

logger = logging.getLogger(__name__)
_tasks: set[asyncio.Task] = set()

broadcast_router = Router(name="admin_broadcast")
broadcast_router.message.filter(IsAdmin())
broadcast_router.callback_query.filter(IsAdmin())


class BroadcastSG(StatesGroup):
    message = State()
    confirm = State()


# ── Resumable Broadcast Task ──────────────────────────────────────────────────

async def run_resumable_broadcast(
    bot: Bot,
    session_maker: async_sessionmaker[AsyncSession],
    job_id: int,
) -> None:
    """Execute or resume a broadcast job with database checkpoints."""
    while True:
        async with session_maker() as session:
            job = await session.scalar(
                select(BroadcastJob).where(BroadcastJob.id == job_id).with_for_update()
            )
            if not job or job.status == BroadcastStatus.COMPLETED:
                return
            recipient = (await session.execute(
                select(User.id, User.telegram_id)
                .where(User.is_active.is_(True), User.is_banned.is_(False), User.id > job.last_user_id)
                .order_by(User.id).limit(1)
            )).first()
            if recipient is None:
                admin_id = job.admin_id
                success_count, fail_count = job.success_count, job.fail_count
                job.status = BroadcastStatus.COMPLETED
                await session.commit()
                break

            job.status = BroadcastStatus.IN_PROGRESS
            try:
                await bot.copy_message(chat_id=recipient.telegram_id, from_chat_id=job.from_chat_id,
                                       message_id=job.message_id)
            except TelegramRetryAfter as exc:
                delay = exc.retry_after
            except (TelegramForbiddenError, TelegramBadRequest) as exc:
                logger.info("Broadcast %s recipient %s: %s", job_id, recipient.id, exc)
                job.fail_count += 1
                job.last_user_id = recipient.id
                delay = 0.05
            except TelegramAPIError as exc:
                logger.warning("Broadcast %s temporarily interrupted: %s", job_id, exc)
                delay = 5
            else:
                job.success_count += 1
                job.last_user_id = recipient.id
                delay = 0.05
            await session.commit()
        await asyncio.sleep(delay)
    # ارسال گزارش نهایی به ادمین
    try:
        await bot.send_message(
            chat_id=admin_id,
            text=(
                f"📢 <b>پایان ارسال همگانی!</b>\n\n"
                f"✅ ارسال موفق: <b>{success_count:,}</b>\n"
                f"❌ ناموفق / مسدودشده: <b>{fail_count:,}</b>"
            ),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.error("Failed to send broadcast summary to admin %s: %s", admin_id, exc)


def start_broadcast_worker(bot, session_maker, job_id):
    task = asyncio.create_task(run_resumable_broadcast(bot, session_maker, job_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def stop_broadcast_workers() -> None:
    tasks = tuple(_tasks)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def resume_unfinished_broadcasts(
    bot: Bot, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    """Call this on bot startup to resume jobs interrupted by crashes or restarts."""
    async with session_maker() as session:
        pending_jobs = (
            await session.execute(
                select(BroadcastJob.id).where(
                    BroadcastJob.status.in_(
                        [BroadcastStatus.PENDING, BroadcastStatus.IN_PROGRESS]
                    )
                )
            )
        ).scalars().all()

    for j_id in pending_jobs:
        logger.info("Resuming unfinished broadcast job #%s", j_id)
        start_broadcast_worker(bot, session_maker, j_id)


# ── Handlers ──────────────────────────────────────────────────────────────────

@broadcast_router.callback_query(F.data.in_({"admin_broadcast", "admin:broadcast"}))
@broadcast_router.message(F.text == "/broadcast")
async def start_broadcast(
    update: Union[Message, CallbackQuery],
    state: FSMContext,
) -> None:
    """Initiate broadcast process and prompt admin for message input."""
    text = (
        "📢 <b>ارسال پیام همگانی</b>\n\n"
        "لطفاً پیام خود را (متن، تصویر، ویدیو، فایل، ویس یا فایل صوتی) ارسال کنید:"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ انصراف", callback_data="broadcast:cancel")]
        ]
    )

    if isinstance(update, CallbackQuery):
        await update.answer()
        if update.message:
            await update.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await update.answer(text, reply_markup=kb, parse_mode="HTML")

    await state.set_state(BroadcastSG.message)


@broadcast_router.message(
    BroadcastSG.message,
    F.content_type.in_(
        {
            ContentType.TEXT,
            ContentType.PHOTO,
            ContentType.VIDEO,
            ContentType.DOCUMENT,
            ContentType.AUDIO,
            ContentType.VOICE,
        }
    ),
)
async def receive_broadcast_message(message: Message, state: FSMContext) -> None:
    """Store message ID & Chat ID in FSM context and request confirmation."""
    await state.update_data(
        from_chat_id=message.chat.id,
        message_id=message.message_id,
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ تأیید و ارسال همگانی", callback_data="broadcast:confirm"
                ),
                InlineKeyboardButton(text="❌ انصراف", callback_data="broadcast:cancel"),
            ]
        ]
    )

    await message.reply(
        "❓ <b>آیا از ارسال این پیام به تمامی کاربران اطمینان دارید؟</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await state.set_state(BroadcastSG.confirm)


@broadcast_router.callback_query(BroadcastSG.confirm, F.data.in_({"broadcast:confirm", "broadcast_confirm"}))
async def confirm_broadcast(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    session_maker: async_sessionmaker[AsyncSession],
    bot: Bot,
) -> None:
    """Create BroadcastJob in DB and spawn async worker."""
    await callback.answer()

    data = await state.get_data()
    from_chat_id = data.get("from_chat_id")
    msg_id = data.get("message_id")

    if from_chat_id is None or msg_id is None:
        return
    job_id = await session.scalar(
        insert(BroadcastJob).values(
            admin_id=callback.from_user.id, from_chat_id=from_chat_id,
            message_id=msg_id, status=BroadcastStatus.PENDING,
        ).on_conflict_do_nothing(index_elements=["from_chat_id", "message_id"])
        .returning(BroadcastJob.id)
    )
    await session.commit()
    await state.clear()
    if job_id is None:
        return
    start_broadcast_worker(bot, session_maker, job_id)

    user_count = (
        await session.execute(
            select(func.count(User.id)).where(User.is_active.is_(True), User.is_banned.is_(False))
        )
    ).scalar() or 0

    if callback.message:
        await callback.message.edit_text(
            f"⏳ <b>ارسال همگانی در پس‌زمینه آغاز شد.</b>\n"
            f"پیام شما به <b>{user_count}</b> کاربر ارسال می‌شود.\n"
            f"حتی در صورت ریستارت سرور، روند ارسال حفظ خواهد شد.",
            parse_mode="HTML",
        )

@broadcast_router.callback_query(F.data.in_({"broadcast:cancel", "broadcast_cancel"}))
async def cancel_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    """Cancel the broadcast operation and reset state."""
    await callback.answer("عملیات ارسال همگانی لغو شد.")
    await state.clear()

    if isinstance(callback.message, Message):
        await callback.message.edit_text("❌ <b>فرآیند ارسال همگانی لغو شد.</b>", parse_mode="HTML")
