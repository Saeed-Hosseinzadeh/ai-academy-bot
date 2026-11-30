# webhooks/zibal.py
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from aiohttp import web
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database.models import Invoice, InvoiceStatus, PaymentMethod
from services.payment_settlement import notify_delivery, settle_invoice
from services.zibal_api import verify_zibal_payment

if TYPE_CHECKING:
    from aiogram import Bot
    from core.config import Settings

logger = logging.getLogger(__name__)

def _html_response(title: str, message: str, is_success: bool = True) -> web.Response:
    color = "#27ae60" if is_success else "#e74c3c"
    html = f"""
    <!DOCTYPE html>
    <html lang="fa" dir="rtl">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>{title}</title>
        <style>
            body {{ font-family: Tahoma, sans-serif; text-align: center; padding: 50px; background-color: #f4f6f8; }}
            .card {{ background: white; padding: 30px; border-radius: 12px; box-shadow: 0 4px 10px rgba(0,0,0,0.1); max-width: 400px; margin: auto; }}
            h2 {{ color: {color}; }}
            p {{ font-size: 15px; color: #555; line-height: 1.6; }}
        </style>
    </head>
    <body>
        <div class="card">
            <h2>{title}</h2>
            <p>{message}</p>
            <p><b>می‌توانید این صفحه را ببندید و به ربات تلگرام بازگردید.</b></p>
        </div>
    </body>
    </html>
    """
    return web.Response(text=html, content_type="text/html", charset="utf-8")


async def zibal_callback_handler(request: web.Request) -> web.Response:
    data = dict(request.query)
    if request.method == "POST":
        data.update(await request.post())
    invoice_id = str(data.get("orderId", ""))
    track = str(data.get("trackId", ""))
    if not invoice_id.isascii() or not invoice_id.isdigit() or len(invoice_id) > 10 or not track.isdigit() or len(track) > 32:
        return _html_response("خطا", "شناسه پرداخت نامعتبر است.", False)

    async with request.app["session_factory"]() as session:
        invoice = await session.scalar(select(Invoice).where(
            Invoice.id == int(invoice_id), Invoice.payment_method == PaymentMethod.CARD,
        ).with_for_update())
        if invoice is None or (invoice.tx_hash and invoice.tx_hash != track):
            return _html_response("خطا", "تراکنش با فاکتور تطابق ندارد.", False)
        if invoice.status == InvoiceStatus.PAID and invoice.tx_hash == track:
            return _html_response("پرداخت موفق", "پرداخت قبلاً ثبت شده است.")
        if invoice.status != InvoiceStatus.PENDING or not invoice.user_id:
            return _html_response("خطا", "فاکتور قابل پرداخت نیست.", False)

        verified, _, proof = await verify_zibal_payment(request.app["settings"].ZIBAL_MERCHANT, track)
        # Legacy invoices lack a stored track and require an authoritative order ID.
        order_matches = str(proof.get("orderId", "")) == invoice_id
        if not verified or (not order_matches and (not invoice.tx_hash or proof.get("orderId") is not None)):
            return _html_response("در انتظار تأیید", "تأیید تراکنش از درگاه دریافت نشد.", False)
        try:
            amount = Decimal(str(proof.get("amount")))
        except InvalidOperation:
            amount = None
        if amount != (invoice.amount_irr or invoice.amount) * 10:
            return _html_response("خطا", "مبلغ تراکنش با فاکتور تطابق ندارد.", False)
        invoice.tx_hash = track
        keys = await settle_invoice(session, invoice)
        await session.commit()
        await notify_delivery(session, invoice.id, lambda text: request.app["bot"].send_message(
            invoice.telegram_id, text, parse_mode="HTML"))
    return _html_response("پرداخت موفق", "پرداخت ثبت شد. جزئیات را در ربات مشاهده کنید.")


def create_zibal_app(
    settings: "Settings",
    bot: "Bot",
    session_factory: async_sessionmaker[AsyncSession],
) -> web.Application:
    app = web.Application()
    app["settings"] = settings
    app["bot"] = bot
    app["session_factory"] = session_factory

    app.router.add_get("/health", healthcheck)

    # افزودن تمام مسیرهای ممکن برای جلوگیری از ۴۰۴
    app.router.add_get("/webhook/zibal", zibal_callback_handler)
    app.router.add_post("/webhook/zibal", zibal_callback_handler)
    app.router.add_get("/webhooks/zibal", zibal_callback_handler)
    app.router.add_post("/webhooks/zibal", zibal_callback_handler)
    app.router.add_get("/zibal/callback", zibal_callback_handler)
    app.router.add_post("/zibal/callback", zibal_callback_handler)

    return app


async def healthcheck(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})