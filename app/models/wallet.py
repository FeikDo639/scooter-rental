import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Numeric, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPk


class WalletTxType(str, enum.Enum):
    TOPUP = "TOPUP"  # money in (+)
    RIDE_PAYMENT = "RIDE_PAYMENT"  # ride price (-)
    FINE = "FINE"  # parking fine (-)
    FINE_REFUND = "FINE_REFUND"  # cancelled fine returned (+)


class FineStatus(str, enum.Enum):
    CHARGED = "CHARGED"
    CANCELLED = "CANCELLED"


_TX_TYPES = ",".join(f"'{t.value}'" for t in WalletTxType)
_FINE_STATUSES = ",".join(f"'{s.value}'" for s in FineStatus)


class Wallet(UUIDPk, Timestamps, Base):
    """One wallet per user. `balance` is a cached sum of the ledger, updated under `SELECT ... FOR UPDATE`.

    The balance may go below zero (a ride or a fine is always charged); a user in debt cannot start a ride.
    """

    __tablename__ = "wallets"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), unique=True, nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="KZT")


class WalletTransaction(UUIDPk, Base):
    """Append-only ledger: UPDATE and DELETE are rejected by a database trigger (migration 0005)."""

    __tablename__ = "wallet_transactions"
    __table_args__ = (
        CheckConstraint(f"type IN ({_TX_TYPES})", name="ck_wallet_tx_type"),
        CheckConstraint(
            "(type IN ('TOPUP','FINE_REFUND') AND amount > 0) OR (type IN ('RIDE_PAYMENT','FINE') AND amount < 0)",
            name="ck_wallet_tx_amount_sign",
        ),
        Index("ix_wallet_tx_wallet_created", "wallet_id", "created_at"),
        # A ride is charged at most once, a fine is charged / refunded at most once.
        Index("uq_wallet_tx_ride_payment", "ride_id", unique=True, postgresql_where=text("type = 'RIDE_PAYMENT'")),
        Index("uq_wallet_tx_fine_type", "fine_id", "type", unique=True, postgresql_where=text("fine_id IS NOT NULL")),
    )

    wallet_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("wallets.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # signed
    balance_after: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    ride_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("rides.id"), nullable=True)
    fine_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("fines.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Fine(UUIDPk, Base):
    __tablename__ = "fines"
    __table_args__ = (
        CheckConstraint(f"status IN ({_FINE_STATUSES})", name="ck_fines_status"),
        CheckConstraint("amount > 0", name="ck_fines_amount"),
        # At most one charged fine per ride (concurrent admins cannot double-fine).
        Index("uq_fines_ride_charged", "ride_id", unique=True, postgresql_where=text("status = 'CHARGED'")),
        Index("ix_fines_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    ride_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("rides.id"), nullable=False)
    zone_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("geo_zones.id", ondelete="SET NULL"), nullable=True
    )
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="KZT")
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=FineStatus.CHARGED.value)
    issued_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
