import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.scooter import ScooterStatus


class ScooterCreate(BaseModel):
    serial_number: str = Field(min_length=3, max_length=64, pattern=r"^[A-Z0-9-]+$")
    model: str = Field(min_length=1, max_length=64)
    battery_level: int = Field(default=100, ge=0, le=100)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class ScooterUpdate(BaseModel):
    model: str | None = Field(default=None, min_length=1, max_length=64)
    battery_level: int | None = Field(default=None, ge=0, le=100)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class ScooterStatusChange(BaseModel):
    status: ScooterStatus
    reason: str = Field(default="admin_change", min_length=1, max_length=64)


class ScooterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    serial_number: str
    model: str
    status: ScooterStatus
    battery_level: int
    lat: float
    lng: float
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ScooterPage(BaseModel):
    items: list[ScooterOut]
    total: int
    limit: int
    offset: int
