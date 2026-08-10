from __future__ import annotations

import logging
from typing import Any
import httpx

logger = logging.getLogger(__name__)

ZIBAL_REQUEST_URL = "https://gateway.zibal.ir/v1/request"
ZIBAL_VERIFY_URL = "https://gateway.zibal.ir/v1/verify"
ZIBAL_START_URL = "https://gateway.zibal.ir/start/"


async def create_zibal_payment(
        merchant: str,
        amount: int,
        callback_url: str,
        description: str = "",
        order_id: str | int | None = None,
) -> tuple[bool, str]:
    """
    ایجاد درگاه پرداخت زیبال
    خروجی: (موفقیت‌آمیز بودن، لینک پرداخت یا پیام خطا)
    """
    payload = {
        "merchant": merchant,
        "amount": amount,
        "callbackUrl": callback_url,
        "description": description,
    }
    if order_id:
        payload["orderId"] = str(order_id)

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(ZIBAL_REQUEST_URL, json=payload)
            data = response.json()

            if data.get("result") == 100:
                track_id = data.get("trackId")
                payment_url = f"{ZIBAL_START_URL}{track_id}"
                return True, payment_url

            message = data.get("message", "خطا در ساخت درگاه زیبال")
            logger.error("Zibal payment creation failed: %s", data)
            return False, message
    except Exception as exc:
        logger.exception("Exception in create_zibal_payment: %s", exc)
        return False, "خطا در ارتباط با درگاه پرداخت زیبال"


async def verify_zibal_payment(
        merchant: str,
        track_id: str | int,
) -> tuple[bool, str, dict[str, Any]]:
    """
    تایید تراکنش زیبال
    """
    payload = {
        "merchant": merchant,
        "trackId": track_id,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(ZIBAL_VERIFY_URL, json=payload)
            data = response.json()

            if data.get("result") == 100:
                return True, "پرداخت با موفقیت تایید شد", data

            message = data.get("message", "تراکنش تایید نشد")
            return False, message, data
    except Exception as exc:
        logger.exception("Exception in verify_zibal_payment: %s", exc)
        return False, "خطا در استعلام درگاه زیبال", {}