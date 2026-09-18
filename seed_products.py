import asyncio
from sqlalchemy import select
from core.database import async_session_factory
from database.models import Category, Product


async def seed_database():
    async with async_session_factory() as session:
        print("🌱 در حال ساخت دسته‌بندی‌ها...")

        # ۱. تعریف و ثبت دسته‌بندی‌ها
        categories_data = [
            {
                "name": "اکانت هوش مصنوعی",
                "slug": "ai-accounts",
                "description": "انواع اکانت‌های اختصاصی و اشتراکی هوش مصنوعی",
            },
            {
                "name": "دوره آموزشی",
                "slug": "educational-courses",
                "description": "دوره‌های تخصصی و کاربردی هوش مصنوعی",
            },
        ]

        categories = {}
        for cat_info in categories_data:
            stmt = select(Category).where(Category.slug == cat_info["slug"])
            result = await session.execute(stmt)
            cat = result.scalar_one_or_none()

            if not cat:
                cat = Category(**cat_info)
                session.add(cat)
                await session.flush()
                print(f"✅ دسته‌بندی '{cat.name}' ساخته شد.")
            else:
                print(f"ℹ️ دسته‌بندی '{cat.name}' از قبل وجود داشت.")
            categories[cat.slug] = cat

        # ۲. تعریف و ثبت محصولات واقعی سند کارفرما
        products_data = [
            # اکانت‌های هوش مصنوعی
            {
                "title": "جمنای پرو ۱۸ ماهه",
                "slug": "gemini-pro-18m",
                "description": "اکانت ۱۸ ماهه جمنای پرو گوگل با دسترسی به ابزارهای پیشرفته",
                "price_irr": 2300000,  # تومان
                "category_id": categories["ai-accounts"].id,
                "is_active": True,
                "meta": {
                    "duration": "18 ماهه",
                    "delivery_method": "ارسال لینک و نحوه فعالسازی",
                    "delivery_time": "بلافاصله بعد از واریز",
                    "warranty": "یک ماه (فقط یک‌بار جایگزین)",
                    "replacement_terms": "غیرفعال شدن",
                    "refund_terms": "فعال نشدن",
                    "support": "یک ماه",
                    "features": "نوت بوک ال ام، گوگل فلو، گوگل واید",
                },
            },
            {
                "title": "GPT یکماه اقتصادی",
                "slug": "gpt-1m-economy",
                "description": "اکانت یک‌ماهه اقتصادی ChatGPT",
                "price_irr": 1500000,  # تومان
                "category_id": categories["ai-accounts"].id,
                "is_active": True,
                "meta": {
                    "duration": "یک ماه",
                    "delivery_method": "ارسال اکانت و نحوه فعالسازی",
                    "delivery_time": "کمتر از ۲۴ ساعت بعد از واریز",
                    "warranty": "-",
                    "support": "-",
                },
            },
            {
                "title": "GPT یکماه استاندارد",
                "slug": "gpt-1m-standard",
                "description": "اکانت یک‌ماهه استاندارد ChatGPT با گارانتی ۱۵ روزه",
                "price_irr": 1900000,  # تومان
                "category_id": categories["ai-accounts"].id,
                "is_active": True,
                "meta": {
                    "duration": "یک ماه",
                    "delivery_method": "ارسال اکانت و نحوه فعالسازی",
                    "delivery_time": "کمتر از ۲۴ ساعت بعد از واریز",
                    "warranty": "۱۵ روز (فقط یک‌بار جایگزین)",
                    "replacement_terms": "غیرفعال شدن",
                    "refund_terms": "بن شدن سراسری",
                    "support": "۱۵ روز",
                },
            },
            {
                "title": "GPT یکماه طلایی",
                "slug": "gpt-1m-gold",
                "description": "اکانت یک‌ماهه طلایی ChatGPT با پشتیبانی و گارانتی کامل",
                "price_irr": 2300000,  # تومان
                "category_id": categories["ai-accounts"].id,
                "is_active": True,
                "meta": {
                    "duration": "یک ماه",
                    "delivery_method": "ارسال اکانت و نحوه فعالسازی",
                    "delivery_time": "کمتر از ۲۴ ساعت بعد از واریز",
                    "warranty": "یک ماه (فقط یک‌بار جایگزین)",
                    "replacement_terms": "غیرفعال شدن",
                    "refund_terms": "بن شدن سراسری",
                    "support": "یک ماه",
                },
            },
            # دوره‌های آموزشی
            {
                "title": "دوره استادی جمنای",
                "slug": "gemini-mastery-course",
                "description": "دوره جامع آموزش استادی و تسلط بر Gemini",
                "price_irr": 6900000,  # تومان
                "category_id": categories["educational-courses"].id,
                "is_active": True,
                "meta": {
                    "duration": "یک ماه",
                    "warranty": "یک هفته",
                    "refund_terms": "یک هفته",
                    "topics_count": "۳۵ سرفصل",
                },
            },
            {
                "title": "دوره نوت بوک ال ام (NotebookLM)",
                "slug": "notebooklm-course",
                "description": "دوره تخصصی مدیریت دانش و تحلیل اسناد با NotebookLM",
                "price_irr": 4900000,  # تومان
                "category_id": categories["educational-courses"].id,
                "is_active": True,
                "meta": {
                    "duration": "یک ماه",
                    "warranty": "یک هفته",
                    "refund_terms": "یک هفته",
                    "topics_count": "۱۷ سرفصل",
                },
            },
        ]

        print("📦 در حال ساخت و به‌روزرسانی محصولات...")
        for prod_info in products_data:
            stmt = select(Product).where(Product.slug == prod_info["slug"])
            result = await session.execute(stmt)
            existing_prod = result.scalar_one_or_none()

            if not existing_prod:
                product = Product(**prod_info)
                session.add(product)
                print(f"  🟢 محصول '{prod_info['title']}' ثبت شد.")
            else:
                for key, val in prod_info.items():
                    setattr(existing_prod, key, val)
                print(f"  🟡 محصول '{prod_info['title']}' به‌روزرسانی شد.")

        await session.commit()
        print("\n✨ تمامی دسته‌بندی‌ها و محصولات با موفقیت در دیتابیس ثبت شدند!")


if __name__ == "__main__":
    asyncio.run(seed_database())