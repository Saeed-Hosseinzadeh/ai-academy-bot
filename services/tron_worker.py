from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Any

import aiohttp

from core.config import config


class TronWorker:
    TRONGRID_BASE_URL = "https://api.trongrid.io"
    # Official USDT TRC-20 Mainnet Contract Address
    USDT_CONTRACT_ADDRESS = "TR7NHqJEKQxGTCi8q8ZY4pL8otSzgjLj6t"
    USDT_DECIMALS = Decimal("1000000")

    def __init__(
        self,
        session: aiohttp.ClientSession | None = None,
        api_key: str | None = None,
        timeout: aiohttp.ClientTimeout | None = None,
    ) -> None:
        self.wallet_address = config.TRON_WALLET_ADDRESS
        self._session = session
        self._api_key = api_key
        self._timeout = timeout or aiohttp.ClientTimeout(total=20)

    async def check_address_transfers(
        self,
        min_amount_usdt: float,
    ) -> list[dict[str, Any]]:
        min_amount = Decimal(str(min_amount_usdt)).quantize(
            Decimal("0.000001"),
            rounding=ROUND_DOWN,
        )

        params = {
            "limit": 200,
            "only_to": "true",
            "contract_address": self.USDT_CONTRACT_ADDRESS,
        }

        url = f"{self.TRONGRID_BASE_URL}/v1/accounts/{self.wallet_address}/transactions/trc20"

        response_data = await self._get(url, params=params)
        transfers = response_data.get("data", [])

        matched_transfers: list[dict[str, Any]] = []

        for transfer in transfers:
            to_address = transfer.get("to")
            if to_address != self.wallet_address:
                continue

            raw_value = transfer.get("value")
            transaction_id = transfer.get("transaction_id")

            if raw_value is None or not transaction_id:
                continue

            amount = (Decimal(str(raw_value)) / self.USDT_DECIMALS).quantize(
                Decimal("0.000001"),
                rounding=ROUND_DOWN,
            )

            if amount < min_amount:
                continue

            matched_transfers.append(
                {
                    "txid": transaction_id,
                    "amount_usdt": float(amount),
                    "amount_raw": str(raw_value),
                    "from_address": transfer.get("from"),
                    "to_address": to_address,
                    "block_timestamp": transfer.get("block_timestamp"),
                    "token_info": transfer.get("token_info", {}),
                    "confirmed": transfer.get("confirmed", True),
                    "raw": transfer,
                }
            )

        return matched_transfers

    async def _get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._session is not None:
            return await self._get_with_session(self._session, url, params)

        async with aiohttp.ClientSession(timeout=self._timeout) as session:
            return await self._get_with_session(session, url, params)

    async def _get_with_session(
        self,
        session: aiohttp.ClientSession,
        url: str,
        params: dict[str, Any] | None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if self._api_key:
            headers["TRON-PRO-API-KEY"] = self._api_key

        async with session.get(url, params=params, headers=headers) as response:
            response.raise_for_status()
            return await response.json()