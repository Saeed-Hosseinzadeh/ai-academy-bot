# services/tron_worker.py
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from core.config import settings
import aiohttp
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from services.payment_settlement import settle_invoice, notify_delivery, deliver_inventory

from database.models import DiscountCode, Invoice, InvoiceStatus, Order, OrderStatus, PaymentMethod

logger = logging.getLogger(__name__)


TRON_DECIMALS = Decimal("1000000")


@dataclass(slots=True)
class TronTransfer:
    """A normalized representation of a USDT TRC-20 transfer on Tron."""

    txid: str
    amount_usdt: Decimal
    to_address: str
    from_address: str | None
    confirmed: bool
    block_timestamp: datetime
    raw: dict[str, Any]


class TronWorkerError(Exception):
    """Base error for the Tron worker."""


class TronAPIError(TronWorkerError):
    """Raised when the TronGrid API returns an error."""


class TronWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        tron_api_key: str | None,
        usdt_contract_address: str,
        merchant_wallet_address: str,
        poll_interval_seconds: int = 20,
        invoice_ttl_minutes: int = 45,
        request_timeout_seconds: int = 20,
        max_network_retries: int = 4,
        min_confirmations: int = 1,
        bot=None,
    ) -> None:
        self.bot = bot
        self.session_factory = session_factory
        self.tron_api_key = tron_api_key
        self.usdt_contract_address = usdt_contract_address.strip()
        self.merchant_wallet_address = merchant_wallet_address.strip()
        self.poll_interval_seconds = poll_interval_seconds
        self.invoice_ttl_minutes = invoice_ttl_minutes
        self.request_timeout_seconds = request_timeout_seconds
        self.max_network_retries = max_network_retries
        self.min_confirmations = min_confirmations
        self._stop_event = asyncio.Event()
        self._http_session: aiohttp.ClientSession | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        logger.info(
            "TRON worker started | wallet=%s | contract=%s | poll_interval=%ss",
            self.merchant_wallet_address,
            self.usdt_contract_address,
            self.poll_interval_seconds,
        )

        timeout = aiohttp.ClientTimeout(total=self.request_timeout_seconds)
        headers = {}
        if self.tron_api_key:
            headers["TRON-PRO-API-KEY"] = self.tron_api_key

        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as http_session:
            self._http_session = http_session
            try:
                while not self._stop_event.is_set():
                    try:
                        await self.retry_pending_delivery()
                        if self.merchant_wallet_address:
                            await self.process_pending_invoices()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Unhandled exception in TRON worker loop")

                    try:
                        await asyncio.wait_for(
                            self._stop_event.wait(),
                            timeout=self.poll_interval_seconds,
                        )
                    except asyncio.TimeoutError:
                        pass
            finally:
                self._http_session = None
                logger.info("TRON worker stopped")

    async def stop(self) -> None:
        """Request a graceful stop of the worker loop."""
        self._stop_event.set()

    # ------------------------------------------------------------------
    # TronGrid API
    # ------------------------------------------------------------------
    async def get_recent_transfers(
        self,
        *,
        min_timestamp: datetime,
        limit: int = 200,
    ) -> list[TronTransfer]:
        """Fetch recent incoming USDT transfers for the merchant wallet.

        Transfers are filtered to confirmed, incoming-to-merchant USDT
        transactions. Each returned transfer carries its own `to_address`,
        so callers can map by destination wallet reliably.
        """
        if self._http_session is None:
            raise TronWorkerError("HTTP session is not initialized")

        min_timestamp_ms = int(min_timestamp.timestamp() * 1000)
        params = {
            "limit": str(limit),
            "only_confirmed": "true",
            "only_to": "true",
            "order_by": "block_timestamp,desc",
            "min_timestamp": str(min_timestamp_ms),
            "contract_address": self.usdt_contract_address,
        }

        url = (
            f"https://api.trongrid.io/v1/accounts/"
            f"{self.merchant_wallet_address}/transactions/trc20"
        )

        transfers_data = []
        seen = set()
        while True:
            page = await self._request_json_with_retry("GET", url, params=params)
            transfers_data.extend(page["data"])
            cursor = page.get("meta", {}).get("fingerprint")
            if not cursor:
                break
            if cursor in seen:
                raise TronAPIError("Repeated TronGrid pagination cursor")
            seen.add(cursor)
            params["fingerprint"] = cursor

        transfers: list[TronTransfer] = []
        for item in transfers_data:
            try:
                to_address = str(item.get("to", "")).strip()
                contract_address = str(item.get("token_info", {}).get("address", "")).strip()
                txid = str(item.get("transaction_id", "")).strip()

                if not txid:
                    continue
                if to_address != self.merchant_wallet_address:
                    continue
                if contract_address != self.usdt_contract_address:
                    continue

                amount_usdt = self._normalize_trc20_amount(item.get("value"))

                confirmed = bool(item.get("confirmed", True))
                if not confirmed:
                    continue

                block_timestamp_ms = item.get("block_timestamp")
                if block_timestamp_ms is None:
                    continue
                block_timestamp = datetime.fromtimestamp(
                    int(block_timestamp_ms) / 1000,
                    tz=timezone.utc,
                )

                transfer = TronTransfer(
                    txid=txid,
                    amount_usdt=amount_usdt,
                    to_address=to_address,
                    from_address=str(item.get("from", "")).strip() or None,
                    confirmed=confirmed,
                    block_timestamp=block_timestamp,
                    raw=item,
                )
                transfers.append(transfer)
            except Exception:
                logger.exception("Failed to parse TRON transfer item | raw=%s", item)

        logger.info(
            "Fetched recent TRON transfers | count=%s | min_timestamp=%s",
            len(transfers),
            min_timestamp.isoformat(),
        )
        return transfers

    # ------------------------------------------------------------------
    # Invoice processing
    # ------------------------------------------------------------------
    async def retry_pending_delivery(self) -> None:
        async with self.session_factory() as session:
            ids = list(await session.scalars(select(Order.invoice_id).join(Invoice).where(
                Invoice.status == InvoiceStatus.PAID,
                Order.status == OrderStatus.PROCESSING,
            ).distinct()))
        for invoice_id in ids:
            async with self.session_factory() as session:
                invoice = await session.scalar(select(Invoice).where(
                    Invoice.id == invoice_id,
                ).with_for_update(skip_locked=True))
                if invoice is None:
                    continue
                keys = await deliver_inventory(session, invoice)
                await session.commit()
        if self.bot:
            async with self.session_factory() as session:
                due = (await session.execute(select(Invoice.id, Invoice.telegram_id).where(
                    Invoice.delivery_due_at <= datetime.now(timezone.utc)
                ).order_by(Invoice.delivery_due_at).limit(100))).all()
                for invoice_id, telegram_id in due:
                    await notify_delivery(session, invoice_id, lambda text: self.bot.send_message(
                        telegram_id, text, parse_mode="HTML"))

    async def process_pending_invoices(self) -> None:
        # Legacy checkouts have no unique amount reservation. Leave them for
        # manual reconciliation, even if someone submits a matching public txid.
        async with self.session_factory() as session:
            pending = (await session.execute(select(Invoice.id, Invoice.created_at).where(
                Invoice.payment_method == PaymentMethod.CRYPTO,
                Invoice.status == InvoiceStatus.PENDING,
                Invoice.deposit_address == self.merchant_wallet_address,
            ).order_by(Invoice.id))).all()
        if not pending:
            return
        transfers = await self.get_recent_transfers(min_timestamp=self._ensure_aware(min(row.created_at for row in pending)))
        by_amount = {}
        for transfer in transfers:
            by_amount.setdefault(transfer.amount_usdt, []).append(transfer)

        for invoice_id, _ in pending:
            async with self.session_factory() as session:
                invoice = await session.scalar(select(Invoice).where(
                    Invoice.id == invoice_id, Invoice.status == InvoiceStatus.PENDING,
                ).with_for_update(skip_locked=True))
                if invoice is None:
                    continue
                created = self._ensure_aware(invoice.created_at)
                deadline = created + timedelta(minutes=self.invoice_ttl_minutes)
                match = next((t for t in by_amount.get(invoice.amount_usdt, ())
                              if t.confirmed and t.to_address == invoice.deposit_address
                              and created <= t.block_timestamp <= deadline), None)
                if match is None:
                    if datetime.now(timezone.utc) > deadline + timedelta(minutes=30):
                        invoice.status = InvoiceStatus.EXPIRED
                        await session.execute(update(Order).where(Order.invoice_id == invoice.id).values(status=OrderStatus.CANCELLED))
                        if invoice.discount_code_id:
                            await session.execute(update(DiscountCode).where(
                                DiscountCode.id == invoice.discount_code_id, DiscountCode.used_count > 0,
                            ).values(used_count=DiscountCode.used_count - 1))
                        await session.commit()
                    continue
                invoice.tx_hash = match.txid.lower()
                try:
                    keys = await settle_invoice(session, invoice)
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    logger.exception("Transaction reference conflict for invoice %s", invoice_id)
                    continue
                if self.bot:
                    await notify_delivery(session, invoice.id, lambda text: self.bot.send_message(
                        invoice.telegram_id, text, parse_mode="HTML"))

    async def _request_json_with_retry(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if self._http_session is None:
            raise TronWorkerError("HTTP session is not initialized")

        last_error: Exception | None = None

        for attempt in range(1, self.max_network_retries + 1):
            try:
                async with self._http_session.request(method, url, params=params) as response:
                    response_text = await response.text()

                    if response.status >= 500:
                        raise TronAPIError(
                            f"TRON API server error: status={response.status}, body={response_text[:1000]}"
                        )

                    if response.status >= 400:
                        raise TronAPIError(
                            f"TRON API client error: status={response.status}, body={response_text[:1000]}"
                        )

                    payload = await response.json(content_type=None)
                    logger.debug(
                        "TRON API request successful | method=%s | url=%s | attempt=%s",
                        method,
                        url,
                        attempt,
                    )
                    return payload

            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, TronAPIError) as exc:
                last_error = exc
                sleep_seconds = min(2 ** (attempt - 1), 10)
                logger.warning(
                    "TRON API request failed | method=%s | url=%s | attempt=%s/%s | "
                    "retry_in=%ss | error=%s",
                    method,
                    url,
                    attempt,
                    self.max_network_retries,
                    sleep_seconds,
                    repr(exc),
                )
                if attempt < self.max_network_retries:
                    await asyncio.sleep(sleep_seconds)

        logger.error(
            "TRON API request exhausted retries | method=%s | url=%s | error=%s",
            method,
            url,
            repr(last_error),
        )
        raise TronAPIError(f"TRON API request failed after retries: {last_error!r}")

    def _normalize_trc20_amount(self, raw_value: Any) -> Decimal:
        """Convert a raw TRC-20 integer value (6 decimals) into a Decimal USDT amount."""
        value = self._to_decimal(raw_value)
        return (value / TRON_DECIMALS).quantize(Decimal("0.000001"))

    def _to_decimal(self, value: Any) -> Decimal:
        """Safely coerce any value to Decimal via str to avoid float precision issues."""
        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise TronWorkerError(f"Invalid decimal value: {value!r}") from exc

    def _is_invoice_expired(self, *, invoice: Invoice, now: datetime) -> bool:
        created_at = self._ensure_aware(invoice.created_at)
        return created_at + timedelta(minutes=self.invoice_ttl_minutes) < now

    def _ensure_aware(self, dt: datetime) -> datetime:
        """Force a timezone-aware UTC datetime, assuming naive == UTC."""
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)


async def run_tron_worker(session_factory, bot=None):
    worker = TronWorker(
        session_factory=session_factory,
        bot=bot,
        tron_api_key=getattr(settings, "TRON_API_KEY", None),
        # در صورت عدم وجود در تنظیمات، آدرس رسمی کانترکت USDT شبکه ترون قرار داده می‌شود
        usdt_contract_address=getattr(settings, "USDT_CONTRACT_ADDRESS", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"),
        # نام متغیر به TRON_WALLET_ADDRESS تغییر یافت
        merchant_wallet_address=getattr(settings, "TRON_WALLET_ADDRESS", ""),
    )
    await worker.start()