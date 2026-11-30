from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
import pytest
from database.models import Base, User, Product, License
from database.session import build_engine, build_session_factory
from services.expiry_worker import _process_once

@pytest.mark.asyncio
async def test_expiry_reminder_sent_once_for_due_license():
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    factory = build_session_factory(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        user, product = User(telegram_id=100), Product(title="Demo", slug="demo")
        session.add_all([user, product])
        await session.flush()
        for days in (2, 5):
            session.add(License(key=str(days), user_id=user.id, product_id=product.id, is_used=True,
                                expires_at=datetime.now(timezone.utc) + timedelta(days=days)))
        await session.commit()
    bot = AsyncMock()
    await _process_once(bot, factory)
    await _process_once(bot, factory)
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["chat_id"] == 100
    await engine.dispose()
