import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPk


class ReservationStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"          # scooter is held for the user
    CANCELLED = "CANCELLED"    # user/admin cancelled
    EXPIRED = "EXPIRED"        # TTL passed (set by worker / lazy check)
    CONVERTED = "CONVERTED"    # turned into a ride (rides module)


_STATUSES = ",".join(f"'{s.value}'" for s in ReservationStatus)


class Reservation(UUIDPk, Timestamps, Base):
    __tablename__ = "reservations"
    __table_args__ = (
        CheckConstraint(f"status IN ({_STATUSES})", name="ck_reservations_status"),
        CheckConstraint("expires_at > created_at", name="ck_reservations_expiry"),
        # DB-level guarantees (second line of defence after row locks):
        # one ACTIVE reservation per user and per scooter.
        Index("uq_reservations_active_user", "user_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
        Index("uq_reservations_active_scooter", "scooter_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
        Index("ix_reservations_status_expires", "status", "expires_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    scooter_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("scooters.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=ReservationStatus.ACTIVE.value)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
