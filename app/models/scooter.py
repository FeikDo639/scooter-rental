import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPk


class ScooterStatus(str, enum.Enum):
    AVAILABLE = "AVAILABLE"
    RESERVED = "RESERVED"
    IN_RIDE = "IN_RIDE"
    MAINTENANCE = "MAINTENANCE"
    OFFLINE = "OFFLINE"


_STATUSES = ",".join(f"'{s.value}'" for s in ScooterStatus)


class Scooter(UUIDPk, Timestamps, Base):
    __tablename__ = "scooters"
    __table_args__ = (
        CheckConstraint(f"status IN ({_STATUSES})", name="ck_scooters_status"),
        CheckConstraint("battery_level BETWEEN 0 AND 100", name="ck_scooters_battery"),
        CheckConstraint("lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="ck_scooters_coords"),
        Index("ix_scooters_status_battery", "status", "battery_level"),
    )

    serial_number: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=ScooterStatus.AVAILABLE.value)
    battery_level: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScooterStatusLog(UUIDPk, Base):
    """Append-only audit of every scooter state transition."""

    __tablename__ = "scooter_status_log"
    __table_args__ = (Index("ix_status_log_scooter_created", "scooter_id", "created_at"),)

    scooter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scooters.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str] = mapped_column(String(16), nullable=False)
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
