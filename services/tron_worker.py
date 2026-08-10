from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

import httpx
from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import config
from database.models import Invoice, InvoiceStatus, PaymentMethod

logger = logging.getLogger(__name__)

USDT_CONTRACT_ADDRESS = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
USDT_DECIMALS = 6
USDT_QUANT = Decimal("0.000001")


@dataclass(slots=True)
class TronTransfer:
    txid: str
    to_address: str
    from_address: str
    amount_usdt: Decimal
    contract_address: str
    confirmed: bool
    timestamp: Optional[int]
    raw: dict[str, Any]


class TronWorker:
    def __init__(
        self,
        bot: Bot | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        wallet_address: str | None = None,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.bot = bot
        self.session_factory = session_factory
        self.wallet_address = wallet_address or config.TRON_WALLET_ADDRESS
        self.api_key = api_key or getattr(config, "TRONGRID_API_KEY", None)

        self.contract_address = USDT_CONTRACT_ADDRESS
        self.base_url = "https://api.trongrid.io/v1"

        self._external_client = client
        self._timeout = httpx.Timeout(12.0, connect=6.0)

    def _quantize_usdt(self, value: Decimal | str | float) -> Decimal:
        return Decimal(str(value)).quantize(USDT_QUANT, rounding=ROUND_HALF_UP)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client

        return httpx.AsyncClient(
            timeout=self._timeout,
            headers=self._default_headers(),
        )

    def _default_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"accept": "application/json"}
        if self.api_key:
            headers["TRON-PRO-API-KEY"] = self.api_key
        return headers

    async def get_recent_transfers(self, limit: int = 50) -> list[TronTransfer]:
        url = f"{self.base_url}/accounts/{self.wallet_address}/transactions/trc20"
        params = {
            "contract_address": self.contract_address,
            "only_confirmed": "true",
            "limit": limit,
            "order_by": "block_timestamp,desc",
        }

        close_client = self._external_client is None
        client = await self._get_client()

        try:
            response = await client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
            data = payload.get("data", [])

            transfers: list[TronTransfer] = []
            if not isinstance(data, list):
                return transfers

            for item in data:
                if not isinstance(item, dict):
                    continue

                txid = str(item.get("transaction_id") or item.get("txID") or "")
                to_address = str(item.get("to") or item.get("to_address") or "")
                from_address = str(item.get("from") or item.get("from_address") or "")
                contract_address = str(item.get("token_info", {}).get("address") or item.get("contract_address") or "")
                confirmed = bool(item.get("confirmed", True))
                timestamp = item.get("block_timestamp")

                try:
                    value_raw = item.get("value", "0")
                    decimals = int(item.get("token_info", {}).get("decimals", USDT_DECIMALS))
                    amount = Decimal(str(value_raw)) / (Decimal(10) ** decimals)
                    amount = amount.quantize(USDT_QUANT, rounding=ROUND_HALF_UP)
                except Exception:
                    continue

                if not txid:
                    continue

                transfers.append(
                    TronTransfer(
                        txid=txid,
                        to_address=to_address,
                        from_address=from_address,
                        amount_usdt=amount,
                        contract_address=contract_address,
                        confirmed=confirmed,
                        timestamp=timestamp if isinstance(timestamp, int) else None,
                        raw=item,
                    )
                )

            return transfers

        except (httpx.RequestError, httpx.HTTPStatusError) as e:
            logger.warning("TronGrid API request failed (temporary network issue): %s", e)
            return []
        except Exception:
            logger.exception("Unexpected error fetching transactions from TronGrid")
            return []
        finally:
            if close_client:
                await client.aclose()

    async def process_pending_invoices(self) -> None:
        if self.session_factory is None or self.bot is None:
            return

        transfers = await self.get_recent_transfers(limit=100)
        if not transfers:
            return

        transfer_map: dict[str, TronTransfer] = {t.txid: t for t in transfers}

        async with self.session_factory() as session:
            stmt = (
                select(Invoice)
                .where(
                    Invoice.status == InvoiceStatus.PENDING.value,
                    Invoice.payment_method == PaymentMethod.USDT.value,
                    Invoice.txid.is_not(None),
                )
                .with_for_update(skip_locked=True)
            )
            result = await session.execute(stmt)
            pending_invoices = result.scalars().all()

            if not pending_invoices:
                return

            for invoice in pending_invoices:
                if not invoice.txid:
                    continue

                transfer = transfer_map.get(invoice.txid)
                if transfer is None or not transfer.confirmed:
                    continue

                if transfer.contract_address and transfer.contract_address.lower() != self.contract_address.lower():
                    continue

                if transfer.to_address and transfer.to_address.lower() != self.wallet_address.lower():
                    continue

                expected = self._quantize_usdt(invoice.amount_usdt)
                actual = self._quantize_usdt(transfer.amount_usdt)

                if actual < expected:
                    logger.warning(
                        "Invoice %s underpaid: expected=%s actual=%s txid=%s",
                        invoice.id,
                        expected,
                        actual,
                        invoice.txid,
                    )
                    continue

                lock_stmt = (
                    select(Invoice)
                    .where(Invoice.id == invoice.id)
                    .with_for_update()
                )
                locked_invoice = await session.scalar(lock_stmt)

                if locked_invoice is None or locked_invoice.status != InvoiceStatus.PENDING.value:
                    continue

                locked_invoice.status = InvoiceStatus.PAID.value
                locked_invoice.paid_at = datetime.now(timezone.utc)

                try:
                    await session.commit()
                except Exception:
                    await session.rollback()
                    logger.exception("Failed to commit paid invoice %s", locked_invoice.id)
                    continue

                try:
                    await self.bot.send_message(
                        chat_id=locked_invoice.telegram_id,
                        text=(
                            "✅ <b>پرداخت شما با موفقیت تایید شد!</b>\n\n"
                            f"🧾 شناسه فاکتور: <code>#{locked_invoice.id}</code>\n"
                            f"💎 مبلغ: <b>{expected} USDT</b>\n"
                            "سفارش شما در سیستم ثبت شد."
                        ),
                    )
                except Exception:
                    logger.exception(
                        "Failed to notify user %s for invoice %s",
                        locked_invoice.telegram_id,
                        locked_invoice.id,
                    )