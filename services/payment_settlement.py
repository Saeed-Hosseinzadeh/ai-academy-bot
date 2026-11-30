"""Settle a locked invoice and assign inventory in the caller's transaction."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape

from sqlalchemy import select, update

from database.models import InvoiceStatus, License, LicenseStatus, Order, OrderStatus, User


async def settle_invoice(session, invoice):
    if invoice.status != InvoiceStatus.PENDING or invoice.user_id is None:
        raise ValueError("Invoice cannot be settled")

    now = datetime.now(timezone.utc)
    invoice.delivery_due_at = now
    invoice.status = InvoiceStatus.PAID
    invoice.paid_at = now
    keys = await deliver_inventory(session, invoice)
    buyer = await session.get(User, invoice.user_id)
    seen = {invoice.user_id}
    parent_id = buyer.referred_by_id
    for rate in (Decimal("0.15"), Decimal("0.05")):
        if not parent_id or parent_id in seen:
            break
        seen.add(parent_id)
        parent_id = await session.scalar(
            update(User).where(User.id == parent_id)
            .values(wallet_balance=User.wallet_balance + (invoice.amount_irr or 0) * rate)
            .returning(User.referred_by_id)
        )
    if keys:
        invoice.delivery_due_at = datetime.now(timezone.utc)
    return keys


async def deliver_inventory(session, invoice):
    orders = (await session.scalars(select(Order).where(
        Order.invoice_id == invoice.id,
        Order.status.in_([OrderStatus.PENDING, OrderStatus.PROCESSING]),
    ).order_by(Order.id))).all()
    keys = []
    for order in orders:
        available = (await session.scalars(
            select(License).where(
                License.product_id == order.product_id, License.is_used.is_(False),
                License.user_id.is_(None), License.invoice_id.is_(None),
                License.status == LicenseStatus.ACTIVE,
            ).order_by(License.id).limit(order.quantity).with_for_update(skip_locked=True)
        )).all()
        if len(available) < order.quantity:
            order.status = OrderStatus.PROCESSING
            continue
        for license_row in available:
            license_row.is_used = True
            license_row.user_id = invoice.user_id
            license_row.invoice_id = invoice.id
            license_row.expires_at = datetime.now(timezone.utc) + timedelta(days=30)
            keys.append(license_row.key)
        order.status = OrderStatus.COMPLETED
        await session.flush()

    if keys:
        invoice.delivery_due_at = datetime.now(timezone.utc)
    return keys


def delivery_message(invoice_id, keys):
    lines = [f"✅ پرداخت فاکتور {invoice_id} تأیید شد."]
    lines.extend(f"🔑 <code>{escape(key)}</code>" for key in keys)
    if not keys:
        lines.append("سفارش شما در انتظار تحویل توسط پشتیبانی است.")
    return "\n".join(lines)

async def notify_delivery(session, invoice_id, send):
    """Send assigned keys and persist retry state before releasing the invoice lock."""
    from database.models import Invoice
    invoice = await session.scalar(select(Invoice).where(
        Invoice.id == invoice_id, Invoice.delivery_due_at <= datetime.now(timezone.utc),
    ).with_for_update(skip_locked=True).execution_options(populate_existing=True))
    if invoice is None:
        return
    keys = list(await session.scalars(select(License.key).where(License.invoice_id == invoice_id)))
    try:
        await send(delivery_message(invoice_id, keys))
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Delivery postponed for invoice %s", invoice_id)
        invoice.delivery_due_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    else:
        invoice.delivery_due_at = None
    await session.commit()
