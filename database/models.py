import enum
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# Base class with common configurations
class Base(DeclarativeBase):
    """Base class for all SQLAlchemy 2.0 models."""

    # Custom type annotation map to handle timezone-aware datetimes in PostgreSQL
    type_annotation_map = {
        datetime: DateTime(timezone=True)
    }


class UserRole(str, enum.Enum):
    USER = "user"
    ADMIN = "admin"


class InvoiceStatus(str, enum.Enum):
    PENDING = "pending"
    PAID = "paid"
    FAILED = "failed"


class PaymentMethod(str, enum.Enum):
    ZIBAL = "zibal"
    USDT = "usdt"
    WALLET = "wallet"


class LeadStatus(str, enum.Enum):
    PENDING_ADMIN = "pending_admin"
    ANSWERED = "answered"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(
        String(20),
        default=UserRole.USER.value,
        server_default=UserRole.USER.value,
        nullable=False
    )
    wallet_balance: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0", nullable=False)
    referral_code: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)

    # Self-referential relationship for referrals
    referred_by: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_id", ondelete="SET NULL"),
        nullable=True
    )
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    joined_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(timezone.utc),
        server_default=text("TIMEZONE('utc', now())"),
        nullable=False
    )

    # Relationships
    referrals: Mapped[List["User"]] = relationship(
        "User",
        back_populates="referrer",
        remote_side=[telegram_id]
    )
    referrer: Mapped[Optional["User"]] = relationship(
        "User",
        back_populates="referrals",
        remote_side=[telegram_id],
        foreign_keys=[referred_by]
    )

    invoices: Mapped[List["Invoice"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    leads: Mapped[List["ConsultationLead"]] = relationship(back_populates="user", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<User(id={self.id}, telegram_id={self.telegram_id}, full_name='{self.full_name}', role='{self.role}')>"


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    price_irr: Mapped[int] = mapped_column(BigInteger,
                                           nullable=False)  # BigInteger to handle large IRR Rial values safely
    price_usdt: Mapped[Decimal] = mapped_column(Numeric(precision=10, scale=2), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)

    # Relationships
    licenses: Mapped[List["License"]] = relationship(back_populates="product", cascade="all, delete-orphan")
    invoices: Mapped[List["Invoice"]] = relationship(back_populates="product")

    def __repr__(self) -> str:
        return f"<Product(id={self.id}, name='{self.name}', price_irr={self.price_irr}, price_usdt={self.price_usdt})>"


class License(Base):
    __tablename__ = "licenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    license_data: Mapped[str] = mapped_column(String(2000), nullable=False)  # Account details, links, keys
    is_used: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", index=True, nullable=False)

    # Used by reference (Telegram ID for easy joins/history tracing)
    used_by_telegram_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_id", ondelete="SET NULL"),
        nullable=True
    )
    sold_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)

    # Relationships
    product: Mapped["Product"] = relationship(back_populates="licenses")
    user: Mapped[Optional["User"]] = relationship(foreign_keys=[used_by_telegram_id])

    def __repr__(self) -> str:
        return f"<License(id={self.id}, product_id={self.product_id}, is_used={self.is_used})>"


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_id", ondelete="CASCADE"),
        nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False
    )
    amount_irr: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # Using Decimal/Numeric for highly precise USDT payments matching
    amount_usdt: Mapped[Decimal] = mapped_column(Numeric(precision=16, scale=6), nullable=False)

    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)  # zibal, usdt, wallet
    authority: Mapped[Optional[str]] = mapped_column(String(255), unique=True, index=True,
                                                     nullable=True)  # Zibal Authority
    txid: Mapped[Optional[str]] = mapped_column(String(255), unique=True, index=True, nullable=True)  # USDT TxID

    status: Mapped[str] = mapped_column(
        String(20),
        default=InvoiceStatus.PENDING.value,
        server_default=InvoiceStatus.PENDING.value,
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(timezone.utc),
        server_default=text("TIMEZONE('utc', now())"),
        nullable=False
    )
    paid_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)

    # Relationships
    user: Mapped["User"] = relationship(back_populates="invoices")
    product: Mapped["Product"] = relationship(back_populates="invoices")

    def __repr__(self) -> str:
        return f"<Invoice(id={self.id}, telegram_id={self.telegram_id}, status='{self.status}', method='{self.payment_method}')>"


class DiscountCode(Base):
    __tablename__ = "discount_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    discount_percent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    discount_amount: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)  # IRR discount amount
    max_usage: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    current_usage: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(nullable=False)

    def __repr__(self) -> str:
        return f"<DiscountCode(id={self.id}, code='{self.code}', usage='{self.current_usage}/{self.max_usage}')>"


class ConsultationLead(Base):
    __tablename__ = "consultation_leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_id", ondelete="CASCADE"),
        nullable=False
    )
    phone_number: Mapped[str] = mapped_column(String(20), nullable=False)
    consultation_type: Mapped[str] = mapped_column(String(100), nullable=False)

    # Store answers using JSONB for performance and complex data structures (PostgreSQL native)
    user_answers: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[str] = mapped_column(
        String(20),
        default=LeadStatus.PENDING_ADMIN.value,
        server_default=LeadStatus.PENDING_ADMIN.value,
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(timezone.utc),
        server_default=text("TIMEZONE('utc', now())"),
        nullable=False
    )

    # Relationships
    user: Mapped["User"] = relationship(back_populates="leads")

    def __repr__(self) -> str:
        return f"<ConsultationLead(id={self.id}, telegram_id={self.telegram_id}, status='{self.status}')>"