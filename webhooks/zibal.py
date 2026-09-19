# webhooks/zibal.py
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

import aiohttp
from aiohttp import web
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from database.models import Invoice, InvoiceStatus, License, Order, OrderStatus, User

if TYPE_CHECKING:
    from aiogram import Bot
    from core.config import Settings

logger = logging.getLogger(__name__)

ZIBAL_VERIFY_URL = "https://gateway.zibal.ir/v1/verify"

# نرخ‌های بازاریابی دو سطحی
REFERRAL_L1_RATE = Decimal("0.15")  # ۱۵٪ سطح اول
REFERRAL_L2_RATE = Decimal("0.05")  # ۵٪ سطح دوم

LICENSE_VALIDITY_DAYS = 30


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


def _payment_failure_text(status_code: int) -> str:
    messages = {
        -1: "در انتظار پرداخت",
        -2: "خطای داخلی",
        2: "خطا در پرداخت",
        3: "لغو توسط کاربر",
        4: "کارت نامعتبر",
        5: "موجودی ناکافی",
        6: "اطلاعات ورودی نادرست",
        7: "IP نامعتبر",
        8: "خطا در اتصال به درگاه",
        10: "تراکنش تأیید نشد",
        11: "درخواست نامعتبر",
        12: "تراکنش قبلاً تأیید شده",
    }
    return messages.get(status_code, f"خطای ناشناخته (کد {status_code})")


def _to_decimal(value) -> Decimal:
    return Decimal(str(value))


async def _send_delivery_message(bot: "Bot", telegram_id: int, invoice: Invoice, licenses: list[License]) -> None:
    try:
        product_title = invoice.product.title if invoice.product else "محصول"
        lines = [
            "✅ <b>پرداخت شما با موفقیت تأیید شد.</b>\n",
            f"📦 محصول: <b>{product_title}</b>",
        ]
        for lic in licenses:
            lines.append(f"🔑 لایسنس شما: <code>{lic.key}</code>")
            expire_date = (
                lic.expires_at.strftime("%Y-%m-%d")
                if lic.expires_at
                else "نامشخص"
            )
            lines.append(f"⏳ تاریخ انقضا: {expire_date}")

        await bot.send_message(chat_id=telegram_id, text="\n".join(lines), parse_mode="HTML")
    except Exception as exc:
        logger.warning("Could not send delivery message to telegram_id=%s: %s", telegram_id, exc)


async def zibal_callback_handler(request: web.Request) -> web.Response:
    bot: "Bot" = request.app["bot"]
    session_factory: async_sessionmaker[AsyncSession] = request.app["session_factory"]
    settings: "Settings" = request.app["settings"]

    raw_data: dict[str, str | int] = dict(request.query) if request.query else {}

    track_id = str(raw_data.get("trackId", "")).strip() or None
    order_id_str = str(raw_data.get("orderId", "")).strip() or None

    raw_success = raw_data.get("success")
    webhook_status = int(raw_success) if isinstance(raw_success, (int, str)) and str(raw_success).isdigit() else None
    if webhook_status is None:
        raw_status = raw_data.get("status")
        webhook_status = int(raw_status) if isinstance(raw_status, (int, str)) and str(raw_status).isdigit() else -1

    if not order_id_str or not track_id or not order_id_str.isdigit():
        return _html_response("خطا در پرداخت", "اطلاعات تراکنش نامعتبر است.", is_success=False)

    invoice_id = int(order_id_str)

    async with session_factory() as session:
        result = await session.execute(
            select(Invoice)
            .where(Invoice.id == invoice_id)
            .options(
                selectinload(Invoice.user),
                selectinload(Invoice.product),
                selectinload(Invoice.discount_code),
                selectinload(Invoice.orders),
            )
        )
        invoice: Invoice | None = result.scalar_one_or_none()

        if not invoice:
            return _html_response("خطا", "فاکتور مورد نظر یافت نشد.", is_success=False)

        if invoice.status == InvoiceStatus.PAID:
            return _html_response("پرداخت موفق", "این فاکتور قبلاً پرداخت و تحویل داده شده است.")

        if webhook_status != 1:
            invoice.status = InvoiceStatus.FAILED
            await session.commit()
            await bot.send_message(
                chat_id=invoice.telegram_id,
                text=f"❌ پرداخت ناموفق بود.\nدلیل: {_payment_failure_text(webhook_status)}",
            )
            return _html_response("پرداخت ناموفق", _payment_failure_text(webhook_status), is_success=False)

        # 1. VERIFY PAYMENT via Zibal server
        try:
            verify_payload = {
                "merchant": settings.ZIBAL_MERCHANT,
                "trackId": track_id,
            }
            async with aiohttp.ClientSession() as client:
                async with client.post(
                        ZIBAL_VERIFY_URL,
                        json=verify_payload,
                        timeout=aiohttp.ClientTimeout(total=10.0),
                ) as resp:
                    verify_data = await resp.json(content_type=None)
        except Exception:
            logger.exception("Zibal verify failed | track_id=%s", track_id)
            invoice.status = InvoiceStatus.FAILED
            await session.commit()
            return _html_response("خطا در استعلام", "خطا در استعلام تراکنش از درگاه.", is_success=False)

        if verify_data.get("result") not in (100, 101):
            invoice.status = InvoiceStatus.FAILED
            await session.commit()
            return _html_response("پرداخت تایید نشد", "تراکنش توسط شبکه پرداخت تأیید نشد.", is_success=False)

        verified_amount = verify_data.get("amount")
        if verified_amount is not None:
            try:
                paid_amount_rial = _to_decimal(verified_amount)
                invoice_amount_toman = _to_decimal(invoice.amount)
                expected_rial = invoice_amount_toman * Decimal("10")
            except (InvalidOperation, TypeError, ValueError):
                return _html_response("خطای محاسباتی", "مبلغ تراکنش ناهمخوان است.", is_success=False)

            if paid_amount_rial != expected_rial:
                invoice.status = InvoiceStatus.FAILED
                await session.commit()
                return _html_response("خطای مبلغ", "مبلغ واریزی با مبلغ فاکتور مغایرت دارد.", is_success=False)

        # 2. SUCCESS: process orders, deliver licenses
        invoice.status = InvoiceStatus.PAID
        invoice.tx_hash = track_id
        invoice.paid_at = datetime.now(timezone.utc)

        for order in invoice.orders:
            if order.status != OrderStatus.PENDING:
                continue

            lic_result = await session.execute(
                select(License)
                .where(License.product_id == order.product_id, License.is_used.is_(False))
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            license_obj: License | None = lic_result.scalar_one_or_none()

            if license_obj:
                license_obj.is_used = True
                license_obj.user_id = invoice.user_id
                license_obj.invoice_id = invoice.id
                license_obj.expires_at = datetime.now(timezone.utc) + timedelta(days=LICENSE_VALIDITY_DAYS)

                order.status = OrderStatus.COMPLETED
            else:
                invoice.status = InvoiceStatus.PENDING
                order.status = OrderStatus.CANCELLED
                await bot.send_message(
                    chat_id=settings.ADMIN_IDS[0],
                    text=f"⚠️ لایسنس برای فاکتور {invoice.id} موجود نیست!"
                )

        if invoice.discount_code:
            invoice.discount_code.used_count += 1

        # 3. Calculate 2-Tier Affiliate Commission (۱۵٪ سطح ۱ + ۵٪ سطح ۲)
        if invoice.user and invoice.user.referred_by_id:
            invoice_amount = _to_decimal(invoice.amount)

            # سطح اول (۱۵٪)
            l1_user_stmt = select(User).where(User.id == invoice.user.referred_by_id)
            l1_user = (await session.execute(l1_user_stmt)).scalar_one_or_none()

            if l1_user:
                l1_commission = invoice_amount * REFERRAL_L1_RATE
                l1_user.wallet_balance = _to_decimal(l1_user.wallet_balance) + l1_commission
                try:
                    await bot.send_message(
                        chat_id=l1_user.telegram_id,
                        text=(
                            f"🎁 <b>پاداش زیرمجموعه‌گیری (سطح ۱)</b>\n\n"
                            f"مبلغ <b>{int(l1_commission):,} تومان</b> (۱۵٪ از خرید زیرمجموعه شما) به کیف پولتان واریز شد."
                        ),
                    )
                except Exception:
                    logger.warning("Could not send L1 commission notice to user_id=%s", l1_user.id)

                # سطح دوم (۵٪)
                if l1_user.referred_by_id:
                    l2_user_stmt = select(User).where(User.id == l1_user.referred_by_id)
                    l2_user = (await session.execute(l2_user_stmt)).scalar_one_or_none()

                    if l2_user:
                        l2_commission = invoice_amount * REFERRAL_L2_RATE
                        l2_user.wallet_balance = _to_decimal(l2_user.wallet_balance) + l2_commission
                        try:
                            await bot.send_message(
                                chat_id=l2_user.telegram_id,
                                text=(
                                    f"🎁 <b>پاداش زیرمجموعه‌گیری (سطح ۲)</b>\n\n"
                                    f"مبلغ <b>{int(l2_commission):,} تومان</b> (۵٪ از خرید زیرمجموعه سطح دو) به کیف پولتان واریز شد."
                                ),
                            )
                        except Exception:
                            logger.warning("Could not send L2 commission notice to user_id=%s", l2_user.id)

        await session.commit()

        # Fetch assigned licenses for delivery
        lic_fetch = await session.execute(
            select(License).where(License.invoice_id == invoice.id)
        )
        assigned_licenses = list(lic_fetch.scalars().all())

        await _send_delivery_message(bot, invoice.telegram_id, invoice, assigned_licenses)

    return _html_response("پرداخت موفقیت‌آمیز", "پرداخت شما با موفقیت انجام شد و لایسنس در تلگرام ارسال گردید.")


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