import asyncio
from logging.config import fileConfig
from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from core.config import settings
from database.models import Base
from bot.localization import LanguagePreference

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()

async def online():
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()

if context.is_offline_mode():
    raise RuntimeError("These migrations inspect the live schema; use online mode.")
asyncio.run(online())
