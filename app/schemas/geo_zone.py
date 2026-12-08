import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.geo_zone import ZoneType


def _validate_polygon(polygon: list[list[float]]) -> list[list[float]]:
    if len(polygon) < 4:
        raise ValueError("Closed polygon must have at least 4 points (first and last point equal)")
    for pt in polygon:
        if len(pt) != 2:
            raise ValueError("Each polygon point must be [lat, lng]")
        lat, lng = pt
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
            raise ValueError("Coordinates out of range: lat in [-90, 90], lng in [-180, 180]")
    if polygon[0] != polygon[-1]:
        raise ValueError("Polygon must be closed (first point must equal last point)")
    distinct = {(p[0], p[1]) for p in polygon[:-1]}
    if len(distinct) < 3:
        raise ValueError("Polygon must have at least 3 distinct vertices")
    return polygon


class GeoZoneCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    type: ZoneType
    polygon: list[list[float]]
    speed_limit_kmh: int | None = Field(default=None, ge=1, le=60)
    is_active: bool = True

    @model_validator(mode="after")
    def check_polygon_and_speed(self) -> "GeoZoneCreate":
        _validate_polygon(self.polygon)
        if self.type == ZoneType.SLOW and self.speed_limit_kmh is None:
            raise ValueError("SLOW zone requires speed_limit_kmh")
        return self


class GeoZoneUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    type: ZoneType | None = None
    polygon: list[list[float]] | None = None
    speed_limit_kmh: int | None = Field(default=None, ge=1, le=60)
    is_active: bool | None = None

    @model_validator(mode="after")
    def check_polygon(self) -> "GeoZoneUpdate":
        if self.polygon is not None:
            _validate_polygon(self.polygon)
        return self


class GeoZoneOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    type: ZoneType
    polygon: list[list[float]]
    speed_limit_kmh: int | None
    min_lat: float
    max_lat: float
    min_lng: float
    max_lng: float
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ZoneCheckOut(BaseModel):
    lat: float
    lng: float
    parking_allowed: bool
    zones: list[GeoZoneOut]