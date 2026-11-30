"""
main.py
-------
Bot entry-point.
Wires middlewares, routers, background workers, and the optional Zibal webhook.
"""

import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage
from bot.localization import LanguageMiddleware, localize_request, router as language_router

from core.config import settings
from core.database import async_session_factory, close_db, init_db

# ── Public / user routers ──────────────────────────────────────────────────
from bot.handlers.lead_questions import router as questions_router
from bot.handlers.catalog import router as catalog_router
from bot.handlers.discount_handlers import router as discount_router
from bot.handlers.payment_handlers import router as payment_router
from bot.handlers.ticket_handlers import router as ticket_router
from bot.handlers.user_handlers import router as user_router

# ── Admin routers ──────────────────────────────────────────────────────────
from bot.handlers.admin_handlers import router as admin_router
from bot.handlers.admin_broadcast import broadcast_router, resume_unfinished_broadcasts, stop_broadcast_workers
from bot.handlers.admin_user_manage import router as user_manage_router

# ── Middlewares ────────────────────────────────────────────────────────────
from bot.middlewares.ban_check import BanCheckMiddleware
from bot.middlewares.db_session import DbSessionMiddleware
from bot.middlewares.join_lock import JoinLockMiddleware

# ── Background workers ─────────────────────────────────────────────────────
from services.expiry_worker import run_expiry_worker
from services.tron_worker import run_tron_worker

# ── Webhook app ────────────────────────────────────────────────────────────
from webhooks.zibal import create_zibal_app

# Logging setup
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


# Global instances
bot: Bot | None = None
storage = RedisStorage.from_url(settings.REDIS_URL)
dp = Dispatcher(storage=storage, events_isolation=storage.create_isolation(), session_maker=async_session_factory)

# Register Middlewares
for observer in (dp.message, dp.callback_query):
    observer.outer_middleware(DbSessionMiddleware())
    observer.outer_middleware(LanguageMiddleware())
    observer.outer_middleware(BanCheckMiddleware())
    observer.outer_middleware(JoinLockMiddleware())

dp.message.filter(F.chat.type == "private")
dp.callback_query.filter(F.message.chat.type == "private")

# Register Routers
dp.include_router(language_router)
dp.include_router(questions_router)
dp.include_router(catalog_router)
dp.include_router(user_router)
dp.include_router(payment_router)
dp.include_router(discount_router)
dp.include_router(ticket_router)

dp.include_router(admin_router)
dp.include_router(broadcast_router)
dp.include_router(user_manage_router)

_tron_task: asyncio.Task | None = None
_expiry_task: asyncio.Task | None = None
_webhook_task: asyncio.Task | None = None


async def on_startup() -> None:
    global _tron_task, _expiry_task, bot

    await init_db()
    logger.info("Database initialized.")

    _tron_task = asyncio.create_task(
        run_tron_worker(session_factory=async_session_factory, bot=bot),
        name="tron_worker",
    )
    _expiry_task = asyncio.create_task(
        run_expiry_worker(bot, async_session_factory),
        name="expiry_worker",
    )

    await resume_unfinished_broadcasts(bot, async_session_factory)
    bot_info = await bot.get_me()
    logger.info("Bot started as @%s (id=%d)", bot_info.username, bot_info.id)
    if settings.TELEGRAM_PROXY:
        logger.info("Telegram proxy enabled")


async def on_shutdown() -> None:
    global _tron_task, _expiry_task

    for task, name in (
        (_tron_task, "tron_worker"),
        (_expiry_task, "expiry_worker"),
    ):
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            logger.info("%s cancelled cleanly.", name)

    await stop_broadcast_workers()
    await close_db()
    logger.info("Database connections closed.")


async def _run_webhook_server() -> None:
    global bot
    app = create_zibal_app(
        bot=bot,
        session_factory=async_session_factory,
        settings=settings,
    )
    from aiohttp import web

    runner = web.AppRunner(app)
    await runner.setup()
    port: int = getattr(settings, "WEBHOOK_PORT", 8080)
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info("Zibal webhook server listening on port %d", port)

    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


async def main() -> None:
    global _webhook_task, bot

    # استفاده از ساختار اختصاصی IPv4AiohttpSession
    bot_session = AiohttpSession(proxy=settings.TELEGRAM_PROXY)

    bot_session.middleware(localize_request)
    bot = Bot(
        token=settings.BOT_TOKEN,
        session=bot_session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    await on_startup()
    _webhook_task = asyncio.create_task(_run_webhook_server(), name="webhook_server")

    polling_task = asyncio.create_task(dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()))
    try:
        done, _ = await asyncio.wait((polling_task, _webhook_task), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        if not polling_task.done():
            polling_task.cancel()
            with suppress(asyncio.CancelledError):
                await polling_task

        if _webhook_task and not _webhook_task.done():
            _webhook_task.cancel()
            with suppress(asyncio.CancelledError):
                await _webhook_task

        await on_shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")