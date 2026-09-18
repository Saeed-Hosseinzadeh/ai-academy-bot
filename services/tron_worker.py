# services/tron_worker.py
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from core.config import settings
import aiohttp
from sqlalchemy import Select, and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from database.models import Invoice, InvoiceStatus, License, PaymentMethod, Product, User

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
    ) -> None:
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
            "order_by": "block_timestamp,desc",
            "min_timestamp": str(min_timestamp_ms),
            "contract_address": self.usdt_contract_address,
        }

        url = (
            f"https://api.trongrid.io/v1/accounts/"
            f"{self.merchant_wallet_address}/transactions/trc20"
        )

        raw_payload = await self._request_json_with_retry("GET", url, params=params)
        transfers_data = raw_payload.get("data", [])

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
    async def process_pending_invoices(self) -> None:
        now = datetime.now(timezone.utc)
        min_timestamp = now - timedelta(minutes=self.invoice_ttl_minutes + 15)

        transfers = await self.get_recent_transfers(min_timestamp=min_timestamp)

        # Build a lookup keyed by destination wallet address.
        # FIXED: do NOT map by txid when querying by deposit address — a
        # deposit address may legitimately receive several transfers, and the
        # same wallet maps to many potential invoices. Mapping by to_address
        # keeps the lookup structure aligned with how invoices are matched.
        transfers_by_deposit_address: dict[str, list[TronTransfer]] = {}
        for transfer in transfers:
            transfers_by_deposit_address.setdefault(transfer.to_address, []).append(transfer)

        async with self.session_factory() as session:
            expired_count = await self._expire_old_pending_invoices(session=session, now=now)
            if expired_count:
                logger.info("Expired old invoices | count=%s", expired_count)

        processed_count = 0

        # Process one invoice at a time; each iteration opens its own session
        # so row locks are held for the full process-and-commit lifecycle.
        while True:
            async with self.session_factory() as session:
                invoice = await self._lock_next_pending_invoice(session=session, now=now)
                if invoice is None:
                    break

                try:
                    changed = await self._process_locked_invoice(
                        session=session,
                        invoice=invoice,
                        transfers_by_deposit_address=transfers_by_deposit_address,
                        now=now,
                    )
                    if changed:
                        processed_count += 1
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Failed processing invoice | invoice_id=%s", invoice.id)
                    await session.rollback()

        logger.info("Finished TRON invoice processing cycle | processed=%s", processed_count)

    async def _process_locked_invoice(
        self,
        *,
        session: AsyncSession,
        invoice: Invoice,
        transfers_by_deposit_address: dict[str, list[TronTransfer]],
        now: datetime,
    ) -> bool:
        logger.info(
            "Processing locked invoice | invoice_id=%s | user=%s | amount_usdt=%s | status=%s",
            invoice.id,
            invoice.telegram_id,
            invoice.amount_usdt,
            invoice.status,
        )

        if invoice.payment_method != PaymentMethod.USDT.value:
            logger.warning(
                "Skipping non-USDT invoice in TRON worker | invoice_id=%s | payment_method=%s",
                invoice.id,
                invoice.payment_method,
            )
            return False

        if invoice.status != InvoiceStatus.PENDING.value:
            logger.debug(
                "Skipping invoice with non-pending status | invoice_id=%s | status=%s",
                invoice.id,
                invoice.status,
            )
            return False

        if self._is_invoice_expired(invoice=invoice, now=now):
            invoice.status = InvoiceStatus.EXPIRED.value
            await session.commit()
            logger.info("Invoice expired during processing | invoice_id=%s", invoice.id)
            return True

        # FIXED MAPPING: look up transfers by the invoice's deposit address.
        matched_transfer = self._find_matching_transfer_for_invoice(
            invoice=invoice,
            transfers=transfers_by_deposit_address.get(invoice.deposit_address, []),
        )

        if matched_transfer is None:
            logger.debug(
                "No matching TRON transfer for invoice | invoice_id=%s | deposit_address=%s",
                invoice.id,
                invoice.deposit_address,
            )
            return False

        # Guard against a transfer already applied to another paid invoice.
        duplicate_tx_stmt = select(Invoice.id).where(
            and_(
                Invoice.txid == matched_transfer.txid,
                Invoice.id != invoice.id,
                Invoice.status == InvoiceStatus.PAID.value,
            )
        )
        duplicate_paid_invoice_id = await session.scalar(duplicate_tx_stmt)
        if duplicate_paid_invoice_id is not None:
            invoice.status = InvoiceStatus.PENDING_SUPPORT.value
            await session.commit()
            logger.warning(
                "Duplicate TxID detected against another paid invoice | "
                "invoice_id=%s | conflicting_invoice_id=%s | txid=%s",
                invoice.id,
                duplicate_paid_invoice_id,
                matched_transfer.txid,
            )
            return True

        invoice.amount_paid_usdt = matched_transfer.amount_usdt
        invoice.txid = matched_transfer.txid
        invoice.paid_at = matched_transfer.block_timestamp
        invoice.status = InvoiceStatus.PAID.value

        license_row = await self._allocate_license_for_invoice(
            session=session,
            invoice=invoice,
            now=now,
        )

        if license_row is None:
            invoice.status = InvoiceStatus.PENDING_SUPPORT.value
            await session.commit()
            logger.error(
                "Invoice paid but no license available; moved to support | "
                "invoice_id=%s | txid=%s",
                invoice.id,
                matched_transfer.txid,
            )
            return True

        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.exception(
                "IntegrityError while committing paid invoice | invoice_id=%s | txid=%s",
                invoice.id,
                matched_transfer.txid,
            )
            raise

        logger.info(
            "Invoice marked as paid and license allocated | "
            "invoice_id=%s | txid=%s | license_id=%s",
            invoice.id,
            matched_transfer.txid,
            license_row.id,
        )
        return True

    async def _allocate_license_for_invoice(
        self,
        *,
        session: AsyncSession,
        invoice: Invoice,
        now: datetime,
    ) -> License | None:
        stmt: Select[tuple[License]] = (
            select(License)
            .where(
                and_(
                    License.product_id == invoice.product_id,
                    License.is_used.is_(False),
                )
            )
            .order_by(License.id.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        result = await session.execute(stmt)
        license_row = result.scalar_one_or_none()

        if license_row is None:
            logger.warning(
                "No free license found for product | invoice_id=%s | product_id=%s",
                invoice.id,
                invoice.product_id,
            )
            return None

        license_row.is_used = True
        license_row.used_by_telegram_id = invoice.telegram_id
        license_row.sold_at = now

        logger.info(
            "Allocated license to invoice | invoice_id=%s | license_id=%s | product_id=%s",
            invoice.id,
            license_row.id,
            invoice.product_id,
        )
        return license_row

    async def _lock_next_pending_invoice(
        self,
        *,
        session: AsyncSession,
        now: datetime,
    ) -> Invoice | None:
        stmt: Select[tuple[Invoice]] = (
            select(Invoice)
            .options(
                selectinload(Invoice.user),
                selectinload(Invoice.orders),
            )
            .where(
                and_(
                    Invoice.status == InvoiceStatus.PENDING.value,
                    Invoice.payment_method == PaymentMethod.USDT.value,
                    # Invoice.deposit_address.is_not(None),
                    or_(Invoice.paid_at.is_(None), Invoice.paid_at <= now),
                )
            )
            .order_by(Invoice.created_at.asc(), Invoice.id.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
        )

        result = await session.execute(stmt)
        invoice = result.scalar_one_or_none()

        if invoice is not None:
            logger.debug(
                "Locked pending invoice | invoice_id=%s | telegram_id=%s",
                invoice.id,
                invoice.telegram_id,
            )
        return invoice

    async def _expire_old_pending_invoices(
        self,
        *,
        session: AsyncSession,
        now: datetime,
    ) -> int:
        threshold = now - timedelta(minutes=self.invoice_ttl_minutes)
        stmt = (
            update(Invoice)
            .where(
                and_(
                    Invoice.status == InvoiceStatus.PENDING.value,
                    Invoice.payment_method == PaymentMethod.USDT.value,
                    Invoice.created_at < threshold,
                )
            )
            .values(status=InvoiceStatus.EXPIRED.value)
        )
        result = await session.execute(stmt)
        await session.commit()
        return int(result.rowcount or 0)

    def _find_matching_transfer_for_invoice(
        self,
        *,
        invoice: Invoice,
        transfers: Iterable[TronTransfer],
    ) -> TronTransfer | None:
        """Find the transfer that satisfies this invoice.

        Priority:
          1. Exact txid match (if the invoice already carries a txid).
          2. Single exact amount match within the invoice validity window.
        Returns None when zero or multiple candidates exist.
        """
        invoice_amount = self._to_decimal(invoice.amount_usdt)
        invoice_created_at = self._ensure_aware(invoice.created_at)
        invoice_expires_at = invoice_created_at + timedelta(minutes=self.invoice_ttl_minutes)

        if invoice.txid:
            for transfer in transfers:
                if transfer.txid == invoice.txid:
                    return transfer

        exact_matches: list[TronTransfer] = []
        for transfer in transfers:
            if transfer.amount_usdt != invoice_amount:
                continue
            if transfer.block_timestamp < invoice_created_at:
                continue
            if transfer.block_timestamp > invoice_expires_at:
                continue
            exact_matches.append(transfer)

        if len(exact_matches) == 1:
            return exact_matches[0]

        if len(exact_matches) > 1:
            logger.warning(
                "Multiple matching transfers found for invoice; manual review needed | "
                "invoice_id=%s | txids=%s",
                invoice.id,
                [item.txid for item in exact_matches],
            )
            return None

        return None

    # ------------------------------------------------------------------
    # HTTP + helpers
    # ------------------------------------------------------------------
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
async def run_tron_worker(session_factory):
    worker = TronWorker(
        session_factory=session_factory,
        tron_api_key=getattr(settings, "TRON_API_KEY", None),
        # در صورت عدم وجود در تنظیمات، آدرس رسمی کانترکت USDT شبکه ترون قرار داده می‌شود
        usdt_contract_address=getattr(settings, "USDT_CONTRACT_ADDRESS", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"),
        # نام متغیر به TRON_WALLET_ADDRESS تغییر یافت
        merchant_wallet_address=getattr(settings, "TRON_WALLET_ADDRESS", ""),
    )
    await worker.start()