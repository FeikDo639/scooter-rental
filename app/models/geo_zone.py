import enum

from sqlalchemy import Boolean, CheckConstraint, Float, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPk


class ZoneType(str, enum.Enum):
    PARKING = "PARKING"
    NO_PARKING = "NO_PARKING"
    SLOW = "SLOW"
    FORBIDDEN = "FORBIDDEN"


_TYPES = ",".join(f"'{t.value}'" for t in ZoneType)


class GeoZone(UUIDPk, Timestamps, Base):
    __tablename__ = "geo_zones"
    __table_args__ = (
        CheckConstraint(f"type IN ({_TYPES})", name="ck_geo_zones_type"),
        CheckConstraint("speed_limit_kmh IS NULL OR speed_limit_kmh > 0", name="ck_geo_zones_speed"),
        CheckConstraint(
            "min_lat BETWEEN -90 AND 90 AND max_lat BETWEEN -90 AND 90 AND min_lat <= max_lat",
            name="ck_geo_zones_lat_bbox",
        ),
        CheckConstraint(
            "min_lng BETWEEN -180 AND 180 AND max_lng BETWEEN -180 AND 180 AND min_lng <= max_lng",
            name="ck_geo_zones_lng_bbox",
        ),
        Index("ix_geo_zones_active_bbox", "is_active", "min_lat", "max_lat", "min_lng", "max_lng"),
        Index("ix_geo_zones_type_active", "type", "is_active"),
    )

    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    polygon: Mapped[list[list[float]]] = mapped_column(JSONB, nullable=False)
    speed_limit_kmh: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_lat: Mapped[float] = mapped_column(Float, nullable=False)
    max_lat: Mapped[float] = mapped_column(Float, nullable=False)
    min_lng: Mapped[float] = mapped_column(Float, nullable=False)
    max_lng: Mapped[float] = mapped_column(Float, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)