from __future__ import annotations

import logging
from aiohttp import web
import httpx
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from sqlalchemy import select

from core.config import config
from core.database import async_session
from database.models import Invoice, InvoiceStatus, Product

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

        # استعلام نهایی تراکنش از زیبال
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                "https://gateway.zibal.ir/v1/verify",
                json={
                    "merchant": getattr(config, "ZIBAL_MERCHANT", "zibal"),
                    "trackId": track_id,
                },
            )
            res_data = response.json()

        logger.info("Zibal verify response for order %s: %s", order_id, res_data)

        # کد 100 یعنی پرداخت با موفقیت تایید شد (101 یعنی قبلاً تایید شده)
        if res_data.get("result") in (100, 101):
            async with async_session() as session:
                invoice = await session.scalar(
                    select(Invoice).where(Invoice.id == int(order_id))
                )
                if invoice and invoice.status != InvoiceStatus.PAID.value:
                    invoice.status = InvoiceStatus.PAID.value

                    product = await session.scalar(
                        select(Product).where(Product.id == invoice.product_id)
                    )
                    await session.commit()

                    # ارسال پیام و تحویل سفارش به کاربر در تلگرام
                    bot = Bot(
                        token=config.BOT_TOKEN,
                        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
                    )
                    try:
                        product_name = product.name if product else "محصول"
                        await bot.send_message(
                            chat_id=invoice.telegram_id,
                            text=(
                                f"🎉 <b>پرداخت شما با موفقیت تایید شد!</b>\n\n"
                                f"📦 محصول: <b>{product_name}</b>\n"
                                f"شماره فاکتور: <code>#{invoice.id}</code>\n"
                                f"کد پیگیری زیبال: <code>{track_id}</code>\n\n"
                                f"با تشکر از خرید شما."
                            ),
                        )
                    except Exception as send_err:
                        logger.exception("Failed to send Telegram message: %s", send_err)
                    finally:
                        await bot.session.close()

            return web.Response(
                text="<h2 style='color:green;text-align:center;'>✅ پرداخت با موفقیت انجام شد. می‌توانید به تلگرام بازگردید.</h2>",
                content_type="text/html",
                charset="utf-8",
            )
        else:
            msg = res_data.get("message", "خطای ناشناخته")
            return web.Response(
                text=f"<h2 style='color:red;text-align:center;'>❌ خطا در تایید تراکنش: {msg}</h2>",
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