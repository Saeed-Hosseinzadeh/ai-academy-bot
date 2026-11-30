from decimal import Decimal
import pytest
from database.models import Base, User, Product, License, Invoice, Order, InvoiceStatus, OrderStatus
from database.session import build_engine, build_session_factory
from services.payment_settlement import settle_invoice

@pytest.mark.asyncio
@pytest.mark.parametrize("stock", [True, False])
async def test_paid_order_preserves_money_and_inventory(stock):
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with build_session_factory(engine)() as session:
        parent = User(telegram_id=1001)
        session.add(parent)
        await session.flush()
        buyer = User(telegram_id=1002, referred_by_id=parent.id)
        product = Product(title="Demo", slug="demo", price_irr=1000)
        session.add_all([buyer, product])
        await session.flush()
        invoice = Invoice(telegram_id=buyer.telegram_id, user_id=buyer.id, product_id=product.id, amount=1000, amount_irr=1000)
        session.add(invoice)
        await session.flush()
        order = Order(user_id=buyer.id, invoice_id=invoice.id, product_id=product.id, quantity=1, unit_price=1000, total_price=1000)
        session.add(order)
        if stock:
            session.add(License(product_id=product.id, key="offline-key"))
        await session.flush()
        keys = await settle_invoice(session, invoice)
        await session.commit()
        await session.refresh(parent)
        assert invoice.status == InvoiceStatus.PAID
        assert order.status == (OrderStatus.COMPLETED if stock else OrderStatus.PROCESSING)
        assert keys == (["offline-key"] if stock else [])
        assert parent.wallet_balance == Decimal("150")
        with pytest.raises(ValueError):
            await settle_invoice(session, invoice)
    await engine.dispose()

@pytest.mark.asyncio
async def test_telegram_failure_retries_only_the_notification():
    from datetime import datetime, timezone, timedelta
    from unittest.mock import AsyncMock
    from services.payment_settlement import notify_delivery
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with build_session_factory(engine)() as s:
        buyer, product = User(telegram_id=701), Product(title="Demo", slug="demo")
        s.add_all([buyer, product])
        await s.flush()
        invoice = Invoice(user_id=buyer.id, telegram_id=701, product_id=product.id, amount=50,
                          status=InvoiceStatus.PAID, delivery_due_at=datetime.now(timezone.utc))
        s.add(invoice)
        await s.flush()
        s.add(License(key="unique-key", product_id=product.id, invoice_id=invoice.id, user_id=buyer.id, is_used=True))
        await s.commit()
        await notify_delivery(s, invoice.id, AsyncMock(side_effect=TimeoutError))
        assert invoice.delivery_due_at is not None
        invoice.delivery_due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await s.commit()
        send = AsyncMock()
        await notify_delivery(s, invoice.id, send)
        await notify_delivery(s, invoice.id, send)
        send.assert_awaited_once()
        assert "unique-key" in send.await_args.args[0]
        assert invoice.delivery_due_at is None
    await engine.dispose()

@pytest.mark.asyncio
async def test_dispatch_english_catalog_and_banned_user(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock
    from aiogram import Bot
    from aiogram.types import Update, Message, Chat, User as Sender
    from aiogram.fsm.storage.memory import MemoryStorage, DisabledEventIsolation
    from bot import localization
    from core.database import async_session_factory, engine
    from main import dp
    from sqlalchemy import select
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(dp.fsm, "storage", MemoryStorage())
    monkeypatch.setattr(dp.fsm, "events_isolation", DisabledEventIsolation())
    bot = Bot("123456:offline")
    send = AsyncMock(return_value=True)
    async def transport(bot, method, timeout=None):
        await localization.localize_request(send, bot, method)
        return True
    monkeypatch.setattr(bot.session, "make_request", transport)
    async def feed(text, number):
        msg = Message(message_id=number, date=datetime.now(timezone.utc), chat=Chat(id=873,type="private"),
                      from_user=Sender(id=873,is_bot=False,first_name="Customer",language_code="en"),text=text)
        await dp.feed_update(bot, Update(update_id=number,message=msg))
    await feed("/start",1)
    keyboard = send.await_args.args[1].reply_markup.keyboard
    await feed(keyboard[0][0].text,2)
    assert "product" in send.await_args.args[1].text.lower()
    async with async_session_factory() as s:
        user = await s.scalar(select(User).where(User.telegram_id==873))
        user.is_banned=True
        await s.commit()
    await feed("/start",3)
    assert "blocked" in send.await_args.args[1].text
    await bot.session.close()
    await engine.dispose()

def test_button_styles_in_telegram_payload():
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram import Bot
    from bot.keyboards.payment_kb import get_payment_method_kb
    from bot.keyboards.reply import get_main_menu_keyboard
    import json
    session = AiohttpSession()
    bot = Bot("123456:offline", session=session)
    for markup, kind, expected in (
        (get_main_menu_keyboard(), "keyboard", {"success", "primary", "danger"}),
        (get_payment_method_kb(1), "inline_keyboard", {"success", "danger", "primary"}),
    ):
        payload = json.loads(session.prepare_value(markup, bot=bot, files={}))
        assert {btn["style"] for row in payload[kind] for btn in row} == expected


def test_storefront_menu_layout():
    from bot.keyboards.reply import get_main_menu_keyboard
    for admin in (False, True):
        rows = get_main_menu_keyboard(is_admin=admin).keyboard
        colors = [[button.style for button in row] for row in rows]
        assert colors == [["success"], ["primary", "primary"], ["danger"], ["primary"]] + ([["primary"]] if admin else [])
