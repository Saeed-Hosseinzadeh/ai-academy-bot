# services/zibal_api.py

from __future__ import annotations

from typing import Any

import aiohttp


class ZibalService:
    REQUEST_URL = "https://gateway.zibal.ir/v1/request"
    VERIFY_URL = "https://gateway.zibal.ir/v1/verify"

    def __init__(
        self,
        merchant: str,
        session: aiohttp.ClientSession | None = None,
        timeout: aiohttp.ClientTimeout | None = None,
    ) -> None:
        self.merchant = merchant
        self._session = session
        self._timeout = timeout or aiohttp.ClientTimeout(total=15)

    async def request_payment(
        self,
        amount_irr: int,
        description: str,
        callback_url: str,
    ) -> dict[str, Any]:
        payload = {
            "merchant": self.merchant,
            "amount": amount_irr,
            "callbackUrl": callback_url,
            "description": description,
        }

        response_data = await self._post(self.REQUEST_URL, payload)

        track_id = response_data.get("trackId")
        result = response_data.get("result")
        message = response_data.get("message")

        if result != 100 or not track_id:
            raise RuntimeError(
                f"Zibal payment request failed: result={result}, message={message}"
            )

        return {
            "track_id": str(track_id),
            "payment_url": f"https://gateway.zibal.ir/start/{track_id}",
            "raw": response_data,
        }

    async def verify_payment(self, track_id: str) -> dict[str, Any]:
        payload = {
            "merchant": self.merchant,
            "trackId": int(track_id),
        }

        response_data = await self._post(self.VERIFY_URL, payload)

        return {
            "success": response_data.get("result") == 100,
            "status": response_data.get("status"),
            "result": response_data.get("result"),
            "message": response_data.get("message"),
            "ref_number": response_data.get("refNumber"),
            "card_number": response_data.get("cardNumber"),
            "paid_at": response_data.get("paidAt"),
            "amount": response_data.get("amount"),
            "raw": response_data,
        }

    async def _post(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self._session is not None:
            return await self._post_with_session(self._session, url, payload)

        async with aiohttp.ClientSession(timeout=self._timeout) as session:
            return await self._post_with_session(session, url, payload)

    async def _post_with_session(
        self,
        session: aiohttp.ClientSession,
        url: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        async with session.post(url, json=payload) as response:
            response.raise_for_status()
            return await response.json()
