import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select

from core.database import async_session, engine
from database.models import Base, User, Product, License, Invoice, InvoiceStatus, PaymentMethod


async def run_tests():
    print("🚀 شروع فرآیند تست...")

    # ۱. ساخت جداول دیتابیس در صورت عدم وجود
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        # ۲. ساخت کاربر نمونه جهت تست
        test_user = await session.scalar(select(User).where(User.telegram_id == 123456789))
        if not test_user:
            test_user = User(
                telegram_id=123456789,
                full_name="کاربر تست",
                referral_code="TEST1234"
            )
            session.add(test_user)
            await session.flush()

        # ۳. ساخت محصول نمونه
        test_product = await session.scalar(select(Product).where(Product.name == "محصول تست سیستم"))
        if not test_product:
            test_product = Product(
                name="محصول تست سیستم",
                price_irr=100000,
                price_usdt=Decimal("2.00")
            )
            session.add(test_product)
            await session.flush()

        # ۴. ساخت ۲ لایسنس نمونه برای محصول
        lic1 = License(product_id=test_product.id, license_data="KEY-AAAA-1111", is_used=False)
        lic2 = License(product_id=test_product.id, license_data="KEY-BBBB-2222", is_used=False)
        session.add_all([lic1, lic2])

        # ۵. ساخت فاکتور معلق
        invoice = Invoice(
            telegram_id=123456789,
            product_id=test_product.id,
            amount_irr=100000,
            amount_usdt=Decimal("2.00"),
            payment_method=PaymentMethod.ZIBAL.value,
            status=InvoiceStatus.PENDING.value
        )
        session.add(invoice)
        await session.commit()

        print(f"✅ دیتای تست ساخته شد. شماره فاکتور: {invoice.id}")

        # ۶. تست تخصیص لایسنس در دیتابیس
        stmt = (
            select(License)
            .where(License.product_id == test_product.id, License.is_used.is_(False))
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        selected_license = await session.scalar(stmt)

        if selected_license:
            selected_license.is_used = True
            selected_license.used_by_telegram_id = 123456789
            selected_license.sold_at = datetime.now(timezone.utc)
            invoice.status = InvoiceStatus.PAID.value
            await session.commit()
            print(f"✅ تست موفق: لایسنس تخصیص‌یافته = {selected_license.license_data}")
        else:
            print("❌ خطای عدم وجود لایسنس")

    print("\n🎉 تست با موفقیت انجام شد!")


if __name__ == "__main__":
    asyncio.run(run_tests())