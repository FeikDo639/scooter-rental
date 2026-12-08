import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, Numeric, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPk


class RideStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    FINISHED = "FINISHED"


class PaymentStatus(str, enum.Enum):
    PENDING = "PENDING"
    PAID = "PAID"
    FAILED = "FAILED"


_RIDE_STATUSES = ",".join(f"'{s.value}'" for s in RideStatus)
_PAY_STATUSES = ",".join(f"'{s.value}'" for s in PaymentStatus)


class Tariff(UUIDPk, Timestamps, Base):
    __tablename__ = "tariffs"
    __table_args__ = (
        CheckConstraint("unlock_fee >= 0", name="ck_tariffs_unlock_fee"),
        CheckConstraint("per_minute >= 0", name="ck_tariffs_per_minute"),
        CheckConstraint("pause_per_minute >= 0", name="ck_tariffs_pause_per_minute"),
        Index("ix_tariffs_active_valid", "is_active", "valid_from"),
    )

    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    unlock_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    per_minute: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    pause_per_minute: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="KZT")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Ride(UUIDPk, Base):
    __tablename__ = "rides"
    __table_args__ = (
        CheckConstraint(f"status IN ({_RIDE_STATUSES})", name="ck_rides_status"),
        CheckConstraint("price_total IS NULL OR price_total >= 0", name="ck_rides_price_total"),
        CheckConstraint("distance_m IS NULL OR distance_m >= 0", name="ck_rides_distance_m"),
        Index("uq_rides_active_user", "user_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
        Index("uq_rides_active_scooter", "scooter_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
        Index("ix_rides_user_started", "user_id", "started_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    scooter_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("scooters.id"), nullable=False)
    tariff_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tariffs.id"), nullable=False)
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("reservations.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=RideStatus.ACTIVE.value)
    unlock_fee_snapshot: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    per_minute_snapshot: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="KZT")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    start_lat: Mapped[float] = mapped_column(Float, nullable=False)
    start_lng: Mapped[float] = mapped_column(Float, nullable=False)
    end_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    distance_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_total: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)


class Payment(UUIDPk, Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(f"status IN ({_PAY_STATUSES})", name="ck_payments_status"),
        CheckConstraint("amount >= 0", name="ck_payments_amount"),
    )

    ride_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rides.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="KZT")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PaymentStatus.PAID.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)