import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.wallet import FineStatus, WalletTxType


class WalletOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    balance: Decimal
    currency: str
    updated_at: datetime


class TopUpRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class WalletTransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    wallet_id: uuid.UUID
    type: WalletTxType
    amount: Decimal
    balance_after: Decimal
    ride_id: uuid.UUID | None
    fine_id: uuid.UUID | None
    created_at: datetime


class TopUpOut(BaseModel):
    wallet: WalletOut
    transaction: WalletTransactionOut


class FineCreate(BaseModel):
    ride_id: uuid.UUID
    # Where the scooter was found. Omit both to use the scooter's current (last telemetry) position.
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    reason: str | None = Field(default=None, min_length=3, max_length=255)


class FineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    ride_id: uuid.UUID
    zone_id: uuid.UUID | None
    lat: float
    lng: float
    amount: Decimal
    currency: str
    reason: str
    status: FineStatus
    issued_by: uuid.UUID
    created_at: datetime
    cancelled_at: datetime | None
