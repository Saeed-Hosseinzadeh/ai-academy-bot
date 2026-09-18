import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from sqlalchemy import select

from core.config import config
from core.database import async_session
from database.models import User, Product, License, Invoice, InvoiceStatus, PaymentMethod

# ⚠️ این عدد را با شناسه عددی تلگرام خودت جایگزین کن
YOUR_TELEGRAM_ID = 100001


async def test_delivery():
    print("🚀 شروع تست ارسال واقعی پیام تلگرام...")

    async with async_session() as session:
        # ۱. ثیت یا دریافت کاربر
        user = await session.scalar(select(User).where(User.telegram_id == YOUR_TELEGRAM_ID))
        if not user:
            user = User(
                telegram_id=YOUR_TELEGRAM_ID,
                full_name="کاربر واقعی تست",
                referral_code="MY_TEST_REF"
            )
            session.add(user)
            await session.flush()

        # ۲. ثبت محصول و لایسنس تست
        product = Product(name="محصول تست واقعی", price_irr=50000, price_usdt=Decimal("1.00"))
        session.add(product)
        await session.flush()

        license_obj = License(product_id=product.id, license_data="REAL-TEST-KEY-9999", is_used=False)
        session.add(license_obj)
        await session.flush()

        # ۳. ساخت فاکتور
        invoice = Invoice(
            telegram_id=YOUR_TELEGRAM_ID,
            product_id=product.id,
            amount_irr=50000,
            amount_usdt=Decimal("1.00"),
            payment_method=PaymentMethod.ZIBAL.value,
            status=InvoiceStatus.PENDING.value
        )
        session.add(invoice)
        await session.commit()

        # ۴. شبیه‌سازی تغییر وضعیت فاکتور به PAID و تخصیص لایسنس
        invoice.status = InvoiceStatus.PAID.value
        invoice.paid_at = datetime.now(timezone.utc)

        license_obj.is_used = True
        license_obj.used_by_telegram_id = YOUR_TELEGRAM_ID
        license_obj.sold_at = datetime.now(timezone.utc)
        await session.commit()

        print("✅ فاکتور در دیتابیس پرداخت‌شده شد و لایسنس رزرو گردید.")

    # ۵. ارسال پیام واقعی به تلگرام
    bot = Bot(token=config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        await bot.send_message(
            chat_id=YOUR_TELEGRAM_ID,
            text=(
                f"🎉 <b>تست موفقیت‌آمیز سیستم تحویل لایسنس!</b>\n\n"
                f"📦 محصول: <b>محصول تست واقعی</b>\n"
                f"🧾 شماره فاکتور: <code>#{invoice.id}</code>\n"
                f"💳 کد پیگیری زیبال: <code>TEST_TRACK_100</code>\n\n"
                f"🔑 <b>لایسنس تحویلی:</b>\n"
                f"<code>REAL-TEST-KEY-9999</code>"
            )
        )
        print("📩 پیام تست با موفقیت به تلگرام شما ارسال شد! تلگرامتان را بررسی کنید.")
    except Exception as e:
        print(f"❌ خطا در ارسال پیام تلگرام: {e}")
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(test_delivery())