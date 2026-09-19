import asyncio
from sqlalchemy import text
from core.database import async_session_factory


async def main():
    async with async_session_factory() as session:
        # ۱. ساخت تایپ ENUM
        await session.execute(text("""
            DO $$ BEGIN
                CREATE TYPE licensestatus AS ENUM ('ACTIVE', 'EXPIRED', 'REVOKED', 'PENDING');
            EXCEPTION
                WHEN duplicate_object THEN null;
            END $$;
        """))

        # ۲. افزودن تک‌تک ستون‌های مورد نیاز
        columns = [
            "key VARCHAR(128)",
            "status licensestatus DEFAULT 'ACTIVE'",
            "warning_sent_at TIMESTAMPTZ DEFAULT NULL",
            "user_id BIGINT",
            "product_id INT",
            "invoice_id INT",
            "is_used BOOLEAN DEFAULT FALSE",
            "created_at TIMESTAMPTZ DEFAULT NOW()",
            "updated_at TIMESTAMPTZ DEFAULT NOW()"
        ]

        for col in columns:
            await session.execute(text(f"ALTER TABLE licenses ADD COLUMN IF NOT EXISTS {col};"))

        await session.commit()
        print("✅ تمام ستون‌های جدول licenses با موفقیت در دیتابیس اعمال شدند!")


if __name__ == "__main__":
    asyncio.run(main())