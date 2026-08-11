import asyncio
from core.database import async_session
from database.models import Product


async def create_test_product():
    async with async_session() as session:
        # استخراج نام تمام ستون‌های تعریف‌شده در مدل Product
        columns = {c.name for c in Product.__table__.columns}
        print(f"🔍 ستون‌های شناسایی‌شده در جدول Product: {columns}")

        data = {}

        # مقداردهی عنوان
        if "name" in columns:
            data["name"] = "دوره جامع هوش مصنوعی (تست)"
        elif "title" in columns:
            data["title"] = "دوره جامع هوش مصنوعی (تست)"

        # مقداردهی توضیحات
        if "description" in columns:
            data["description"] = "آموزش پایتون و شبکه‌های عصبی مصنوعی"

        # مقداردهی قیمت تومانی/ریالی
        if "price_toman" in columns:
            data["price_toman"] = 10000
        elif "price_irr" in columns:
            data["price_irr"] = 100000
        elif "price" in columns:
            data["price"] = 10000

        # مقداردهی قیمت تتری
        if "price_usdt" in columns:
            data["price_usdt"] = 1.0
        elif "price_usd" in columns:
            data["price_usd"] = 1.0

        # مقداردهی محتوا و وضعیت
        if "content_link" in columns:
            data["content_link"] = "https://t.me/example_course_link"
        if "is_active" in columns:
            data["is_active"] = True

        product = Product(**data)
        session.add(product)
        await session.commit()
        print("✅ محصول تست با موفقیت در دیتابیس ثبت شد.")


if __name__ == "__main__":
    asyncio.run(create_test_product())