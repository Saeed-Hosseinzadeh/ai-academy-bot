import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage
from redis.asyncio import Redis

from bot.handlers.admin_handlers import router as admin_router
from bot.handlers.user_handlers import router as user_router
from bot.middlewares.db_session import DbSessionMiddleware
from core.config import config
from core.database import init_db


async def on_startup() -> None:
  await init_db()


async def main() -> None:
  logging.basicConfig(
      level=logging.INFO,
      format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
  )

  redis = Redis.from_url(config.REDIS_URL)
  storage = RedisStorage(redis=redis)

  bot = Bot(
      token=config.BOT_TOKEN,
      default=DefaultBotProperties(parse_mode=ParseMode.HTML),
  )
  dp = Dispatcher(storage=storage)

  # Register Routers (Order is important: admin before user)
  dp.include_router(admin_router)
  dp.include_router(user_router)

  # Register outer middleware on updates
  dp.update.outer_middleware(DbSessionMiddleware())
  dp.startup.register(on_startup)

  try:
    await dp.start_polling(bot)
  finally:
    if bot.session:
      await bot.session.close()
    await redis.aclose()


if __name__ == "__main__":
  asyncio.run(main())