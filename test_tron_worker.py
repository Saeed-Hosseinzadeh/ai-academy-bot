import asyncio
from decimal import Decimal
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from sqlalchemy import select

from core.config import config
from core.database import async_session
from database.models import User, Product, License, Invoice, InvoiceStatus, PaymentMethod
from services.tron_worker import TronWorker, TronTransfer

# ⚠️ آیدی عددی تلگرام خودت را اینجا قرار بده
YOUR_TELEGRAM_ID = 100001


async def test_tron_logic():
    print("🚀 شروع تست منطق TronWorker...")

    async with async_session() as session:
        # ۱. آماده‌سازی کاربر
        user = await session.scalar(select(User).where(User.telegram_id == YOUR_TELEGRAM_ID))
        if not user:
            user = User(telegram_id=YOUR_TELEGRAM_ID, full_name="کاربر تتر", referral_code="TRON_REF")
            session.add(user)
            await session.flush()

        # ۲. ایجاد محصول و لایسنس جدید برای تست
        product = Product(name="اشتراک پریمیوم تتری", price_irr=300000, price_usdt=Decimal("5.00"))
        session.add(product)
        await session.flush()

        license_obj = License(product_id=product.id, license_data="TRON-KEY-5555", is_used=False)
        session.add(license_obj)
        await session.flush()

        # ۳. ساخت فاکتور معلق تتری با TxID مشخص
        mock_txid = "a1b2c3d4e5f67890123456789012345678901234567890123456789012345678"
        invoice = Invoice(
            telegram_id=YOUR_TELEGRAM_ID,
            product_id=product.id,
            amount_irr=300000,
            amount_usdt=Decimal("5.00"),
            payment_method=PaymentMethod.USDT.value,
            authority=None,
            txid=mock_txid,
            status=InvoiceStatus.PENDING.value
        )
        session.add(invoice)
        await session.commit()
        invoice_id = invoice.id
        print(f"✅ فاکتور معلق تتر با ID #{invoice_id} و TxID ساختگی ایجاد شد.")

    # ۴. شبیه‌سازی پردازش TronWorker
    bot = Bot(token=config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    worker = TronWorker(bot=bot, session_factory=async_session)

    # ساخت یک واریزی ساختگی مشابه پاسخ شبکه ترون
    fake_transfer = TronTransfer(
        txid=mock_txid,
        to_address=worker.wallet_address or "TYourWalletAddressHere",
        from_address="TUserSenderAddressHere",
        amount_usdt=Decimal("5.00"),
        contract_address=worker.contract_address,
        confirmed=True,
        timestamp=1600000000,
        raw={}
    )

    # اورراید کردن موقت get_recent_transfers برای تست بدون نیاز به شبکه واقعی
    async def mock_get_transfers(limit: int = 50):
        return [fake_transfer]

    worker.get_recent_transfers = mock_get_transfers

    print("🔄 در حال اجرای process_pending_invoices...")
    await worker.process_pending_invoices()

    # ۵. بررسی نتیجه تغییر وضعیت در دیتابیس
    async with async_session() as session:
        updated_invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id))
        print(f"📌 وضعیت نهایی فاکتور در دیتابیس: {updated_invoice.status}")
        if updated_invoice.status == InvoiceStatus.PAID.value:
            print("🎉 تست TronWorker کاملاً موفقیت‌آمیز بود!")
        else:
            print("❌ خطا: وضعیت فاکتور به PAID تغییر نکرد.")

    await bot.session.close()

if __name__ == "__main__":
    asyncio.run(test_tron_logic())