import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.ride import PaymentStatus, RideStatus


class TariffCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    unlock_fee: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    per_minute: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    pause_per_minute: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=10, decimal_places=2)
    currency: str = Field(default="KZT", min_length=3, max_length=8)
    is_active: bool = True
    valid_from: datetime | None = None


class TariffUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    unlock_fee: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    per_minute: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    pause_per_minute: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    is_active: bool | None = None
    valid_from: datetime | None = None


class TariffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    unlock_fee: Decimal
    per_minute: Decimal
    pause_per_minute: Decimal
    currency: str
    is_active: bool
    valid_from: datetime
    created_at: datetime
    updated_at: datetime


class RideStartRequest(BaseModel):
    scooter_id: uuid.UUID


class RideEndRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ride_id: uuid.UUID
    amount: Decimal
    currency: str
    status: PaymentStatus
    created_at: datetime


class RideOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    scooter_id: uuid.UUID
    tariff_id: uuid.UUID
    reservation_id: uuid.UUID | None
    status: RideStatus
    unlock_fee_snapshot: Decimal
    per_minute_snapshot: Decimal
    currency: str
    started_at: datetime
    ended_at: datetime | None
    start_lat: float
    start_lng: float
    end_lat: float | None
    end_lng: float | None
    distance_m: int | None
    price_total: Decimal | None


class RideDetailOut(RideOut):
    payment: PaymentOut | None = None