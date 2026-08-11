import asyncio
from core.database import async_session
from database.models import Product
from sqlalchemy import select

async def fix_price():
    async with async_session() as session:
        result = await session.execute(select(Product))
        products = result.scalars().all()
        for p in products:
            p.price_irr = 100000  # ۱۰,۰۰۰ تومان به ریال
            p.price_usdt = 1.0    # ۱ دلار/تتر
        await session.commit()
        print("✅ قیمت محصولات با موفقیت اصلاح شد.")

if __name__ == "__main__":
    asyncio.run(fix_price())