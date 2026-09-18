from __future__ import annotations

from datetime import datetime, timezone
import logging
from aiohttp import web
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramForbiddenError
from sqlalchemy import select

from core.config import settings
from core.database import async_session_factory
from database.models import Invoice, InvoiceStatus, License, Product
from services.zibal_api import verify_zibal_payment

logger = logging.getLogger(__name__)


async def zibal_callback_handler(request: web.Request) -> web.Response:
    try:
        track_id = request.query.get("trackId")
        success = request.query.get("success")
        order_id = request.query.get("orderId")

        logger.info(
            "Zibal callback received: trackId=%s, success=%s, orderId=%s",
            track_id, success, order_id
        )

        if success != "1" or not track_id or not order_id:
            return web.Response(
                text="<h2 style='color:red;text-align:center;'>❌ پرداخت ناموفق بود یا توسط کاربر لغو شد.</h2>",
                content_type="text/html",
                charset="utf-8",
            )

        # ۱. استعلام تاییدیه از زیبال
        merchant = getattr(settings, "ZIBAL_MERCHANT", "zibal")
        is_verified, verify_msg, res_data = await verify_zibal_payment(merchant, track_id)

        logger.info("Zibal verify response for order %s: %s", order_id, res_data)

        if not is_verified:
            return web.Response(
                text=f"<h2 style='color:red;text-align:center;'>❌ خطا در تایید تراکنش: {verify_msg}</h2>",
                content_type="text/html",
                charset="utf-8",
            )

        license_code: str | None = None
        product_name: str = "محصول"
        already_paid: bool = False

        # ۲. پردازش دیتابیس با قفل ایمن جهت جلوگیری از Race Condition
        async with async_session_factory() as session:
            stmt = (
                select(Invoice)
                .where(Invoice.id == int(order_id))
                .with_for_update()
            )
            invoice = await session.scalar(stmt)

            if not invoice:
                return web.Response(
                    text="<h2 style='color:red;text-align:center;'>❌ فاکتور مورد نظر یافت نشد.</h2>",
                    content_type="text/html",
                    charset="utf-8",
                )

            if invoice.status == InvoiceStatus.PAID.value:
                already_paid = True
            else:
                invoice.status = InvoiceStatus.PAID.value
                invoice.paid_at = datetime.now(timezone.utc)

                # دریافت اطلاعات محصول
                product = await session.scalar(
                    select(Product).where(Product.id == invoice.product_id)
                )
                if product:
                    product_name = product.name

                # تخصیص اولین لایسنس موجود با قفل کارهای همزمان
                license_stmt = (
                    select(License)
                    .where(
                        License.product_id == invoice.product_id,
                        License.is_used.is_(False),
                    )
                    .with_for_update(skip_locked=True)
                    .limit(1)
                )
                license_obj = await session.scalar(license_stmt)

                if license_obj:
                    license_obj.is_used = True
                    license_obj.used_by_telegram_id = invoice.telegram_id
                    license_obj.sold_at = datetime.now(timezone.utc)
                    license_code = license_obj.license_data
                else:
                    logger.warning(
                        "No available license for product %s (Invoice #%s)",
                        invoice.product_id,
                        invoice.id,
                    )

                await session.commit()

        # ۳. ارسال پیام تحویل لایسنس در تلگرام
        if not already_paid:
            bot = Bot(
                token=settings.BOT_TOKEN,
                default=DefaultBotProperties(parse_mode=ParseMode.HTML)
            )
            try:
                if license_code:
                    msg_text = (
                        f"🎉 <b>پرداخت شما با موفقیت تایید شد!</b>\n\n"
                        f"📦 محصول: <b>{product_name}</b>\n"
                        f"🧾 شماره فاکتور: <code>#{order_id}</code>\n"
                        f"💳 کد پیگیری: <code>{track_id}</code>\n\n"
                        f"🔑 <b>لایسنس / کد دسترسی شما:</b>\n"
                        f"<code>{license_code}</code>"
                    )
                else:
                    msg_text = (
                        f"🎉 <b>پرداخت شما با موفقیت تایید شد!</b>\n\n"
                        f"📦 محصول: <b>{product_name}</b>\n"
                        f"🧾 شماره فاکتور: <code>#{order_id}</code>\n"
                        f"💳 کد پیگیری: <code>{track_id}</code>\n\n"
                        f"⚠️ <b>توجه:</b> به دلیل حجم بالای سفارشات، تحویل لایسنس شما به صف پشتیبانی منتقل شد و تا دقایقی دیگر توسط پشتیبانی برای شما ارسال می‌گردد."
                    )

                await bot.send_message(chat_id=invoice.telegram_id, text=msg_text)

            except TelegramForbiddenError:
                logger.warning("User %s blocked the bot before receiving invoice #%s", invoice.telegram_id, order_id)
            except Exception as send_err:
                logger.exception("Failed to send Telegram message for invoice #%s: %s", order_id, send_err)
            finally:
                await bot.session.close()

        return web.Response(
            text="<h2 style='color:green;text-align:center;'>✅ پرداخت با موفقیت انجام شد. می‌توانید به تلگرام بازگردید.</h2>",
            content_type="text/html",
            charset="utf-8",
        )

    except Exception as exc:
        logger.exception("Unhandled exception in zibal_callback_handler: %s", exc)
        return web.Response(
            text="<h2 style='color:red;text-align:center;'>❌ خطای داخلی سرور هنگام پردازش تراکنش.</h2>",
            content_type="text/html",
            charset="utf-8",
            status=500
        )