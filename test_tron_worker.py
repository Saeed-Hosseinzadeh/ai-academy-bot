"""Offline checkout regressions. All transfers, web requests and Telegram calls are local fixtures."""
import os
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:offline")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database.models import Base, Invoice, InvoiceStatus, License, Order, OrderStatus, PaymentMethod, Product, User
from services.tron_worker import TronTransfer, TronWorker
from webhooks.zibal import zibal_callback_handler


class PaymentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with self.sessions() as session:
            grandparent = User(telegram_id=1)
            parent = User(telegram_id=2, referred_by=grandparent)
            self.buyer = User(telegram_id=3, referred_by=parent)
            product = Product(title="Product", slug="product", price_irr=100, price_usdt=1)
            session.add_all([self.buyer, product])
            await session.flush()
            self.invoice = Invoice(user_id=self.buyer.id, telegram_id=3, product_id=product.id,
                                   amount=Decimal("1.0001"), amount_usdt=Decimal("1.0001"), amount_irr=100,
                                   deposit_address="wallet", payment_method=PaymentMethod.CRYPTO)
            session.add(self.invoice)
            await session.flush()
            session.add(Order(user_id=self.buyer.id, invoice_id=self.invoice.id, product_id=product.id,
                              unit_price=100, total_price=100, quantity=1))
            await session.commit()
        self.bot = AsyncMock()
        self.worker = TronWorker(self.sessions, None, "contract", "wallet", bot=self.bot)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_exact_chain_match_restock_and_replay(self):
        def transfer(amount, wallet="wallet"):
            return TronTransfer("f" * 64, Decimal(amount), wallet, "sender", True, datetime.now(timezone.utc), {})

        self.worker.get_recent_transfers = AsyncMock(return_value=[transfer("1.0000"), transfer("1.0001", "other")])
        await self.worker.process_pending_invoices()
        async with self.sessions() as session:
            self.assertEqual((await session.get(Invoice, self.invoice.id)).status, InvoiceStatus.PENDING)
        self.worker.get_recent_transfers = AsyncMock(return_value=[transfer("1.0001")])
        await self.worker.process_pending_invoices()
        await self.worker.process_pending_invoices()
        async with self.sessions() as session:
            self.assertEqual((await session.get(Invoice, self.invoice.id)).status, InvoiceStatus.PAID)
            self.assertEqual((await session.scalar(select(Order))).status, OrderStatus.PROCESSING)
            session.add(License(product_id=self.invoice.product_id, key="<key>"))
            await session.commit()
        await self.worker.retry_pending_delivery()
        await self.worker.retry_pending_delivery()
        async with self.sessions() as session:
            self.assertEqual((await session.scalar(select(Order))).status, OrderStatus.COMPLETED)
            self.assertEqual((await session.scalar(select(License))).invoice_id, self.invoice.id)
            self.assertEqual(list(await session.scalars(select(User.wallet_balance).order_by(User.telegram_id))), [5, 15, 0])
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertIn("&lt;key&gt;", self.bot.send_message.await_args.args[1])

    async def test_zibal_requires_track_amount_and_matching_order(self):
        async with self.sessions() as session:
            invoice = await session.get(Invoice, self.invoice.id)
            invoice.payment_method, invoice.tx_hash = PaymentMethod.CARD, "123"
            await session.commit()
        request = SimpleNamespace(method="GET", query={"orderId": str(self.invoice.id), "trackId": "123"},
                                  app={"session_factory": self.sessions, "bot": self.bot,
                                       "settings": SimpleNamespace(ZIBAL_MERCHANT="offline")})
        with patch("webhooks.zibal.verify_zibal_payment", new_callable=AsyncMock) as verify:
            for proof in ({}, {"amount": 999}, {"amount": 1000, "orderId": "someone-else"}):
                verify.return_value = True, "", proof
                await zibal_callback_handler(request)
            async with self.sessions() as session:
                self.assertEqual((await session.get(Invoice, self.invoice.id)).status, InvoiceStatus.PENDING)
            verify.return_value = True, "", {"amount": 1000, "orderId": str(self.invoice.id)}
            await zibal_callback_handler(request)
            await zibal_callback_handler(request)
            self.bot.send_message.assert_awaited_once()

    async def test_discounted_wallet_checkout_debits_and_delivers_once(self):
        from bot.handlers.payment_handlers import handle_pay_wallet
        from database.models import DiscountCode
        async with self.sessions() as session:
            buyer = await session.get(User, self.buyer.id)
            buyer.wallet_balance = 150
            coupon = DiscountCode(code="HALF", discount_percent=50, max_usage=1)
            session.add_all([coupon, License(product_id=self.invoice.product_id, key="wallet-key")])
            await session.commit()

        state, callback = AsyncMock(), AsyncMock()
        callback.data = f"pay_wallet:{self.invoice.product_id}"
        callback.message.message_id = 123
        callback.from_user.id = self.buyer.telegram_id
        state.get_data.return_value = dict(product_id=self.invoice.product_id, final_price_irr="50",
                                           applied_discount_id=coupon.id)
        async with self.sessions() as session:
            await handle_pay_wallet(callback, state, session)
        async with self.sessions() as session:
            await handle_pay_wallet(callback, state, session)
        async with self.sessions() as session:
            self.assertEqual((await session.get(User, self.buyer.id)).wallet_balance, 100)
            self.assertEqual((await session.get(DiscountCode, coupon.id)).used_count, 1)
            self.assertEqual((await session.scalar(select(License))).user_id, self.buyer.id)
            self.assertEqual(list(await session.scalars(select(User.wallet_balance).order_by(User.telegram_id))),
                             [Decimal("2.5"), Decimal("7.5"), 100])
