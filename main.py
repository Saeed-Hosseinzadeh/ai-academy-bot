from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timedelta, timezone
import logging

from dotenv import load_dotenv

load_dotenv()

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from sqlalchemy import update

from bot.handlers import admin_handlers, payment_handlers, user_handlers
from bot.middlewares.db_session import DbSessionMiddleware
from bot.web_handlers import zibal_callback_handler
from core.config import config
from core.database import async_session, engine, init_db
from database.models import Invoice, InvoiceStatus
from services.tron_worker import TronWorker

logger = logging.getLogger(__name__)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.update.middleware(DbSessionMiddleware())

    dp.include_router(admin_handlers.router)
    dp.include_router(user_handlers.router)
    dp.include_router(payment_handlers.router)

    return dp


async def start_web_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/zibal/callback", zibal_callback_handler)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", 8080)
    await site.start()
    logger.info("Zibal Callback Web Server listening on http://0.0.0.0:8080")
    return runner


async def expire_old_invoices_worker(stop_event: asyncio.Event) -> None:
    """هر ۳۰ دقیقه فاکتورهای معلقی که بیش از ۱ ساعت گذشته‌اند را EXPIRED می‌کند."""
    logger.info("Invoice expiration worker started.")
    try:
        while not stop_event.is_set():
            try:
                async with async_session() as session:
                    one_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
                    await session.execute(
                        update(Invoice)
                        .where(
                            Invoice.status == InvoiceStatus.PENDING.value,
                            Invoice.created_at <= one_hour_ago,
                        )
                        .values(status=InvoiceStatus.EXPIRED.value)
                    )
                    await session.commit()
            except Exception as e:
                logger.warning("Invoice expiration worker error: %s", e)

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=1800)
            except asyncio.TimeoutError:
                pass
    finally:
        logger.info("Invoice expiration worker stopped cleanly.")


async def tron_background_worker(stop_event: asyncio.Event, bot: Bot) -> None:
    wallet_addr = getattr(
        config, "TRON_DEPOSIT_ADDRESS", getattr(config, "TRON_WALLET_ADDRESS", None)
    )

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


async def on_startup(bot: Bot) -> tuple[asyncio.Task, asyncio.Task, web.AppRunner]:
    await init_db()
    me = await bot.get_me()
    logger.info("Bot started successfully as @%s (%s)", me.username, me.id)

    web_runner = await start_web_server()

    stop_event = asyncio.Event()
    tron_task = asyncio.create_task(tron_background_worker(stop_event, bot))
    tron_task.stop_event = stop_event  # type: ignore[attr-defined]

    expire_task = asyncio.create_task(expire_old_invoices_worker(stop_event))
    expire_task.stop_event = stop_event  # type: ignore[attr-defined]

    return tron_task, expire_task, web_runner


async def on_shutdown(
    bot: Bot,
    tron_task: asyncio.Task | None,
    expire_task: asyncio.Task | None,
    web_runner: web.AppRunner | None,
) -> None:
    if web_runner is not None:
        await web_runner.cleanup()
        logger.info("Zibal Web server stopped cleanly.")

    for task in (tron_task, expire_task):
        if task is not None:
            stop_event = getattr(task, "stop_event", None)
            if isinstance(stop_event, asyncio.Event):
                stop_event.set()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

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
    expire_task: asyncio.Task | None = None
    web_runner: web.AppRunner | None = None

    try:
        tron_task, expire_task, web_runner = await on_startup(bot)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await on_shutdown(bot, tron_task, expire_task, web_runner)


if __name__ == "__main__":
    asyncio.run(main())