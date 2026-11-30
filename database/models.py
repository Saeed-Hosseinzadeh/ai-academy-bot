"""
database/models.py
------------------
SQLAlchemy 2.0 ORM schema for AI Academy Telegram Bot.
Uses Mapped / mapped_column syntax throughout.
"""

from __future__ import annotations

import enum
import secrets
import string
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum as SqlEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)

# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
    }


# ---------------------------------------------------------------------------
# Mixin
# ---------------------------------------------------------------------------

class TimestampMixin:
    """Adds created_at / updated_at audit columns using DB server defaults."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# ---------------------------------------------------------------------------
# Helpers — Referral Code Generator
# ---------------------------------------------------------------------------

_REFERRAL_ALPHABET = string.ascii_uppercase + string.digits
_REFERRAL_LENGTH = 8


def generate_referral_code() -> str:
    """Generate a short, collision-resistant referral code."""
    return "".join(secrets.choice(_REFERRAL_ALPHABET) for _ in range(_REFERRAL_LENGTH))


async def get_unique_referral_code(session) -> str:
    """Generate a referral code guaranteed to be unique in the users table."""
    for _ in range(5):
        candidate = generate_referral_code()
        existing = await session.execute(
            select(User.id).where(User.referral_code == candidate)
        )
        if existing.scalar_one_or_none() is None:
            return candidate
    return generate_referral_code() + secrets.token_hex(2).upper()


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class UserRole(str, enum.Enum):
    ADMIN = "ADMIN"
    USER = "USER"
    SUPER_ADMIN = "SUPER_ADMIN"


class InvoiceStatus(str, enum.Enum):
    PENDING = "pending"
    PAID = "paid"
    FAILED = "failed"
    EXPIRED = "expired"
    REFUNDED = "refunded"


class PaymentMethod(str, enum.Enum):
    CRYPTO = "crypto"
    CARD = "card"
    WALLET = "wallet"
    USDT = "usdt"


class LeadStatus(str, enum.Enum):
    NEW = "NEW"
    PENDING_ADMIN = "PENDING_ADMIN"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    REJECTED = "REJECTED"
    ANSWERED = "ANSWERED"


class OrderStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class TicketStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class LicenseStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    SUSPENDED = "suspended"


class WithdrawalStatus(str, enum.Enum):
    PENDING = "pending"
    PAID = "paid"
    REJECTED = "rejected"


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    role: Mapped[UserRole] = mapped_column(
        SqlEnum(UserRole, name="userrole"), default=UserRole.USER, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    wallet_balance: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0.0000"), nullable=False
    )

    referral_code: Mapped[str] = mapped_column(
        String(16), unique=True, nullable=False, index=True, default=generate_referral_code
    )

    referred_by_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    referred_by: Mapped[Optional["User"]] = relationship(
        "User", remote_side="User.id", back_populates="referrals", foreign_keys=[referred_by_id]
    )
    referrals: Mapped[list["User"]] = relationship(
        "User", back_populates="referred_by", foreign_keys=[referred_by_id]
    )

    licenses: Mapped[list["License"]] = relationship("License", back_populates="user")
    invoices: Mapped[list["Invoice"]] = relationship("Invoice", back_populates="user")
    orders: Mapped[list["Order"]] = relationship("Order", back_populates="user")
    consultation_leads: Mapped[list["ConsultationLead"]] = relationship(
        "ConsultationLead", back_populates="user"
    )
    tickets: Mapped[list["Ticket"]] = relationship("Ticket", back_populates="user")
    withdrawals: Mapped[list["WithdrawalRequest"]] = relationship(
        "WithdrawalRequest", back_populates="user"
    )


class Category(TimestampMixin, Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    parent_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )

    parent: Mapped[Optional["Category"]] = relationship(
        "Category", remote_side="Category.id", back_populates="children"
    )
    children: Mapped[list["Category"]] = relationship("Category", back_populates="parent")
    products: Mapped[list["Product"]] = relationship("Product", back_populates="category")


class Product(TimestampMixin, Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    slug: Mapped[str] = mapped_column(String(256), unique=True, nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Dual currency pricing - Decimal
    price_irr: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=Decimal("0.0000"))
    price_usdt: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 4), nullable=True, default=Decimal("0.0000"))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    meta: Mapped[Optional[dict]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), nullable=True)

    category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )

    # Backwards compatibility property
    @property
    def price(self) -> Decimal:
        return self.price_irr

    # Relationships
    category: Mapped[Optional["Category"]] = relationship("Category", back_populates="products")
    licenses: Mapped[list["License"]] = relationship("License", back_populates="product")
    order_items: Mapped[list["Order"]] = relationship("Order", back_populates="product")
    invoices: Mapped[list["Invoice"]] = relationship("Invoice", back_populates="product")


class License(TimestampMixin, Base):
    __tablename__ = "licenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    status: Mapped[LicenseStatus] = mapped_column(
        SqlEnum(LicenseStatus, name="licensestatus"),
        default=LicenseStatus.ACTIVE,
        nullable=False,
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    warning_sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    product_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    invoice_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )

    user: Mapped[Optional["User"]] = relationship("User", back_populates="licenses")
    product: Mapped[Optional["Product"]] = relationship("Product", back_populates="licenses")
    invoice: Mapped[Optional["Invoice"]] = relationship("Invoice", back_populates="licenses")
    is_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class DiscountCode(TimestampMixin, Base):
    __tablename__ = "discount_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    discount_percent: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    discount_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 4), nullable=True)

    max_usage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    invoices: Mapped[list["Invoice"]] = relationship("Invoice", back_populates="discount_code")


class Invoice(TimestampMixin, Base):
    __tablename__ = "invoices"
    __table_args__ = (
        Index("ix_invoices_status_telegram_id", "status", "telegram_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # Base amount
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)

    # Currency-specific amounts
    amount_irr: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 4), nullable=True)
    amount_usdt: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 4), nullable=True)

    status: Mapped[InvoiceStatus] = mapped_column(
        SqlEnum(InvoiceStatus, name="invoicestatus"),
        default=InvoiceStatus.PENDING,
        nullable=False,
    )
    payment_method: Mapped[Optional[PaymentMethod]] = mapped_column(
        SqlEnum(PaymentMethod, name="paymentmethod"),
        nullable=True
    )
    delivery_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    deposit_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tx_hash: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Foreign Keys
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    discount_code_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("discount_codes.id", ondelete="SET NULL"), nullable=True
    )
    product_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )

    # Relationships
    user: Mapped[Optional["User"]] = relationship("User", back_populates="invoices")
    discount_code: Mapped[Optional["DiscountCode"]] = relationship(
        "DiscountCode", back_populates="invoices"
    )
    product: Mapped["Product"] = relationship("Product", back_populates="invoices")
    licenses: Mapped[list["License"]] = relationship("License", back_populates="invoice")
    orders: Mapped[list["Order"]] = relationship("Order", back_populates="invoice")


class Order(TimestampMixin, Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    status: Mapped[OrderStatus] = mapped_column(
        SqlEnum(OrderStatus, name="orderstatus"),
        default=OrderStatus.PENDING,
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    total_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)

    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    product_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    invoice_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )

    user: Mapped[Optional["User"]] = relationship("User", back_populates="orders")
    product: Mapped[Optional["Product"]] = relationship("Product", back_populates="order_items")
    invoice: Mapped[Optional["Invoice"]] = relationship("Invoice", back_populates="orders")


class ConsultationLead(TimestampMixin, Base):
    __tablename__ = "consultation_leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(256), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[LeadStatus] = mapped_column(
        SqlEnum(LeadStatus, name="leadstatus"),
        default=LeadStatus.NEW,
        nullable=False,
    )

    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    user: Mapped[Optional["User"]] = relationship("User", back_populates="consultation_leads")


# ---------------------------------------------------------------------------
# Ticket Models
# ---------------------------------------------------------------------------

class Ticket(TimestampMixin, Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[TicketStatus] = mapped_column(
        SqlEnum(TicketStatus, name="ticketstatus"),
        default=TicketStatus.OPEN,
        nullable=False,
        index=True,
    )
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    user: Mapped[Optional["User"]] = relationship("User", back_populates="tickets")
    replies: Mapped[list["TicketReply"]] = relationship(
        "TicketReply", back_populates="ticket", cascade="all, delete-orphan"
    )


class TicketReply(TimestampMixin, Base):
    __tablename__ = "ticket_replies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_staff: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    ticket_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    ticket: Mapped["Ticket"] = relationship("Ticket", back_populates="replies")
    author: Mapped[Optional["User"]] = relationship("User")


# ---------------------------------------------------------------------------
# Withdrawal Models
# ---------------------------------------------------------------------------

class WithdrawalRequest(TimestampMixin, Base):
    __tablename__ = "withdrawal_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    payout_method: Mapped[str] = mapped_column(String(32), nullable=False)  # payout_trc20 یا payout_sheba
    payout_address: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[WithdrawalStatus] = mapped_column(
        SqlEnum(WithdrawalStatus, name="withdrawalstatus"),
        default=WithdrawalStatus.PENDING,
        nullable=False,
    )

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    user: Mapped["User"] = relationship("User", back_populates="withdrawals")


class BroadcastStatus(str, enum.Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class BroadcastJob(TimestampMixin, Base):
    __tablename__ = "broadcast_jobs"
    __table_args__ = (Index("uq_broadcast_source", "from_chat_id", "message_id", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(BigInteger)
    from_chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[BroadcastStatus] = mapped_column(
        SqlEnum(BroadcastStatus, name="broadcaststatus"), default=BroadcastStatus.PENDING
    )
    last_user_id: Mapped[int] = mapped_column(default=0)
    success_count: Mapped[int] = mapped_column(default=0)
    fail_count: Mapped[int] = mapped_column(default=0)

class LeadQuestion(Base):
    __tablename__ = "lead_questions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    keyword: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt: Mapped[str] = mapped_column(String(256), nullable=False)
