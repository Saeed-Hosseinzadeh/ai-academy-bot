# services/zibal_api.py
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp
from core.config import settings

logger = logging.getLogger(__name__)

ZIBAL_REQUEST_URL = "https://gateway.zibal.ir/v1/request"
ZIBAL_VERIFY_URL = "https://gateway.zibal.ir/v1/verify"
ZIBAL_START_URL = "https://gateway.zibal.ir/start/"
ZIBAL_REQUEST_TIMEOUT = 30.0  # Increased timeout for reliable connections

# Result codes from Zibal
RESULT_SUCCESS = 100
RESULT_ALREADY_VERIFIED = 101

# Status codes for payment outcomes
STATUS_PAID = 1
STATUS_WAITING = -1
STATUS_INTERNAL_ERROR = -2
STATUS_PAYMENT_ERROR = 2
STATUS_CANCELED = 3
STATUS_INVALID_CARD = 4
STATUS_INSUFFICIENT_BALANCE = 5
STATUS_INVALID_INPUT = 6
STATUS_INVALID_IP = 7
STATUS_GATEWAY_CONNECTION_ERROR = 8

# Messages for each non-success status code
STATUS_MESSAGES: dict[int, str] = {
    STATUS_WAITING: "در انتظار پرداخت",
    STATUS_INTERNAL_ERROR: "خطای داخلی",
    STATUS_PAYMENT_ERROR: "خطا در پرداخت",
    STATUS_CANCELED: "لغو توسط کاربر",
    STATUS_INVALID_CARD: "کارت نامعتبر",
    STATUS_INSUFFICIENT_BALANCE: "موجودی ناکافی",
    STATUS_INVALID_INPUT: "اطلاعات ورودی نادرست",
    STATUS_INVALID_IP: "IP نامعتبر",
    STATUS_GATEWAY_CONNECTION_ERROR: "خطا در اتصال به درگاه",
}


def payment_status_message(status_code: int) -> str:
    """Map a Zibal status code to a human-readable Persian message."""
    return STATUS_MESSAGES.get(status_code, f"خطای ناشناخته (کد {status_code})")


async def create_zibal_payment(
    merchant: str,
    amount: int,  # in Rial (IRR)
    callback_url: str,
    description: str = "",
    order_id: str | int | None = None,
) -> tuple[bool, str]:
    """Create a Zibal payment gateway session.

    Returns:
        (True, payment_url) on success, or
        (False, error_message) on failure.
    """
    payload: dict[str, Any] = {
        "merchant": merchant,
        "amount": amount,
        "callbackUrl": callback_url,
        "description": description,
    }
    if order_id is not None:
        payload["orderId"] = str(order_id)

    try:
        timeout = aiohttp.ClientTimeout(total=ZIBAL_REQUEST_TIMEOUT)
        # trust_env=False ensures system HTTP_PROXY/HTTPS_PROXY env vars are IGNORED
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as client:
            async with client.post(
                ZIBAL_REQUEST_URL,
                json=payload,
                proxy=settings.ZIBAL_PROXY  # None = Direct connection
            ) as response:
                data = await _read_json_response(response)

        result_code = data.get("result")
        if result_code == RESULT_SUCCESS:
            track_id = data.get("trackId")
            if not track_id:
                logger.error("Zibal request succeeded but trackId missing | payload=%s", data)
                return False, "پاسخ نامعتبر از درگاه زیبال"

            payment_url = f"{ZIBAL_START_URL}{track_id}"
            return True, payment_url

        message = data.get("message") or f"خطای زیبال (کد {result_code})"
        logger.error(
            "Zibal payment creation failed | result=%s | message=%s",
            result_code,
            message,
        )
        return False, message

    except asyncio.TimeoutError:
        logger.exception("Timeout while creating Zibal payment")
        return False, "زمان ارتباط با درگاه زیبال به پایان رسید"
    except aiohttp.ClientError as exc:
        logger.exception("Network error while creating Zibal payment: %s", exc)
        return False, "خطا در ارتباط با درگاه پرداخت زیبال"
    except Exception as exc:
        logger.exception("Unexpected error in create_zibal_payment: %s", exc)
        return False, "خطا در ساخت درگاه زیبال"


async def verify_zibal_payment(
    merchant: str,
    track_id: str | int,
) -> tuple[bool, str, dict[str, Any]]:
    """Verify a Zibal transaction by its track ID.

    Returns:
        (True, message, data) when the payment is verified successfully,
        (False, error_message, data) otherwise.
    """
    payload = {
        "merchant": merchant,
        "trackId": str(track_id),
    }

    try:
        timeout = aiohttp.ClientTimeout(total=ZIBAL_REQUEST_TIMEOUT)
        # trust_env=False ensures system HTTP_PROXY/HTTPS_PROXY env vars are IGNORED
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as client:
            async with client.post(
                ZIBAL_VERIFY_URL,
                json=payload,
                proxy=settings.ZIBAL_PROXY  # None = Direct connection
            ) as response:
                data = await _read_json_response(response)

        # result=100 means verified now, result=101 means verified previously
        result_code = data.get("result")
        if result_code == RESULT_SUCCESS:
            return True, "پرداخت با موفقیت تایید شد", data
        if result_code == RESULT_ALREADY_VERIFIED:
            return True, "پرداخت قبلاً تایید شده است", data

        message = data.get("message") or f"تراکنش تایید نشد (کد {result_code})"
        return False, message, data

    except asyncio.TimeoutError:
        logger.exception("Timeout while verifying Zibal payment | track_id=%s", track_id)
        return False, "زمان استعلام درگاه زیبال به پایان رسید", {}
    except aiohttp.ClientError as exc:
        logger.exception("Network error while verifying Zibal payment: %s", exc)
        return False, "خطا در استعلام درگاه زیبال", {}
    except Exception as exc:
        logger.exception("Unexpected error in verify_zibal_payment | track_id=%s: %s", track_id, exc)
        return False, "خطا در استعلام درگاه زیبال", {}


async def _read_json_response(response: aiohttp.ClientResponse) -> dict[str, Any]:
    """Read and parse a JSON response, raising on bad payloads."""
    try:
        data = await response.json(content_type=None)
    except (aiohttp.ContentTypeError, ValueError) as exc:
        text = await response.text()
        logger.error("Zibal returned non-JSON response | status=%s | body=%s", response.status, text[:500])
        raise aiohttp.ClientError("Invalid JSON from Zibal gateway") from exc

    if not isinstance(data, dict):
        logger.error("Zibal returned unexpected payload type | status=%s", response.status)
        raise aiohttp.ClientError("Unexpected payload from Zibal gateway")

    return data