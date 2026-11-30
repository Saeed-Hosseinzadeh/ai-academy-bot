"""
services/expiry_worker.py

Periodic background worker that scans for ACTIVE licenses expiring within
the next 3 days and sends a one-time Telegram warning with a renewal button.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from database.models import License, LicenseStatus

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

EXPIRY_WARNING_WINDOW_DAYS: int = 3            # warn when expires_at <= now + 3 days
WORKER_INTERVAL_SECONDS: int = 3 * 60 * 60     # run every 3 hours


def _build_renewal_keyboard(product_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 تمدید اشتراک",
                    callback_data=f"select_product:{product_id}",
                )
            ]
        ]
    )


async def _notify_user(bot: Bot, license_row: License) -> bool:
    """Send the expiry warning to a single user. Returns True on success."""
    user = getattr(license_row, "user", None)

    if user is None or getattr(user, "telegram_id", None) is None:
        logger.warning(
            "License id=%s has no associated user/telegram_id; skipping.",
            license_row.id,
        )
        return False

    # ✅ اصلاح: استفاده از زمان Aware (UTC) برای جلوگیری از TypeError
    now = datetime.now(timezone.utc)

    # اطمینان از اینکه expires_at نیز Timezone-aware باشد
    expires_at = license_row.expires_at
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    days_left = max((expires_at - now).days, 0)

    text = (
        "⚠️ <b>هشدار انقضای اشتراک</b>\n\n"
        f"اشتراک شما برای محصول با شناسه <code>{license_row.product_id}</code> "
        f"تا <b>{days_left} روز دیگر</b> منقضی می‌شود.\n\n"
        "برای جلوگیری از قطع دسترسی، همین حالا تمدید کنید."
    )

    try:
        await bot.send_message(
            chat_id=user.telegram_id,
            text=text,
            reply_markup=_build_renewal_keyboard(license_row.product_id),
        )
        return True
    except TelegramAPIError as exc:
        logger.error(
            "Failed to send expiry warning to telegram_id=%s (license id=%s): %s",
            user.telegram_id,
            license_row.id,
            exc,
        )
        return False


async def _process_once(
    bot: Bot,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Single pass: find qualifying licenses and notify each user, one by one."""
    # ✅ اصلاح: استفاده از datetime.now(timezone.utc)
    now = datetime.now(timezone.utc)
    threshold = now + timedelta(days=EXPIRY_WARNING_WINDOW_DAYS)

    async with session_factory() as session:
        stmt = (
            select(License)
            .where(
                License.status == LicenseStatus.ACTIVE,
                License.expires_at.is_not(None),
                License.expires_at > now,
                License.expires_at <= threshold,
                License.warning_sent_at.is_(None),
            )
            .options(selectinload(License.user))
        )

        result = await session.execute(stmt)
        licenses = result.scalars().all()

        if not licenses:
            logger.info("Expiry worker: no licenses require a warning this cycle.")
            return

        logger.info("Expiry worker: found %d license(s) to warn.", len(licenses))

        for license_row in licenses:
            try:
                sent = await _notify_user(bot, license_row)
                if sent:
                    # ✅ اصلاح: مقداردهی warning_sent_at با زمان UTC استاندارد
                    license_row.warning_sent_at = datetime.now(timezone.utc)
                    session.add(license_row)
                    await session.commit()
            except Exception:  # noqa: BLE001 - isolate failures per-license
                logger.exception(
                    "Unhandled error while processing license id=%s; "
                    "continuing with the next license.",
                    license_row.id,
                )
                await session.rollback()


async def run_expiry_worker(
    bot: Bot,
    session_factory: async_sessionmaker[AsyncSession],
    interval_seconds: int = WORKER_INTERVAL_SECONDS,
) -> None:
    """
    Infinite-loop entry point. Launch with asyncio.create_task() from
    main.py's on_startup and cancel it in on_shutdown.
    """
    logger.info(
        "Expiry worker started. interval=%ss warning_window=%sd",
        interval_seconds,
        EXPIRY_WARNING_WINDOW_DAYS,
    )
    try:
        while True:
            try:
                await _process_once(bot, session_factory)
            except Exception:  # noqa: BLE001 - never let one bad cycle kill the loop
                logger.exception("Expiry worker cycle failed unexpectedly.")

            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        logger.info("Expiry worker received cancellation; shutting down gracefully.")
        raise