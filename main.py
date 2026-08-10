from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.handlers import admin_handlers, payment_handlers, user_handlers
from bot.middlewares.db_session import DbSessionMiddleware
from core.config import config
from core.database import async_session, engine, init_db
from services.tron_worker import TronWorker

logger = logging.getLogger(__name__)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()

    # ثبت میدلور دیتابیس برای تزریق AsyncSession به تمام هندلرها
    dp.update.middleware(DbSessionMiddleware())

    # ثبت روترها به ترتیب اولویت
    dp.include_router(admin_handlers.router)
    dp.include_router(user_handlers.router)
    dp.include_router(payment_handlers.router)

    return dp


async def tron_background_worker(stop_event: asyncio.Event, bot: Bot) -> None:
    """هر ۶۰ ثانیه فاکتورهای USDT در حالت PENDING را بررسی می‌کند."""
    wallet_addr = getattr(config, "TRON_DEPOSIT_ADDRESS", getattr(config, "TRON_WALLET_ADDRESS", None))

    worker = TronWorker(
        bot=bot,
        session_factory=async_session,
        wallet_address=wallet_addr,
    )

    logger.info("TRON background worker started.")

    try:
        while not stop_event.is_set():
            try:
                await worker.process_pending_invoices()
            except Exception as e:
                logger.warning("TRON worker iteration soft-failed: %s", e)

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
    finally:
        logger.info("TRON background worker stopped cleanly.")


async def on_startup(bot: Bot) -> asyncio.Task:
    await init_db()
    me = await bot.get_me()
    logger.info("Bot started successfully as @%s (%s)", me.username, me.id)

    stop_event = asyncio.Event()
    task = asyncio.create_task(tron_background_worker(stop_event, bot))
    task.stop_event = stop_event  # type: ignore[attr-defined]
    return task


async def on_shutdown(bot: Bot, tron_task: asyncio.Task | None) -> None:
    if tron_task is not None:
        stop_event = getattr(tron_task, "stop_event", None)
        if isinstance(stop_event, asyncio.Event):
            stop_event.set()

        tron_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await tron_task

    await bot.session.close()
    await engine.dispose()
    logger.info("Bot stopped cleanly.")


async def main() -> None:
    setup_logging()

    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    dp = build_dispatcher()

    tron_task: asyncio.Task | None = None
    try:
        tron_task = await on_startup(bot)
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        await on_shutdown(bot, tron_task)


if __name__ == "__main__":
    asyncio.run(main())