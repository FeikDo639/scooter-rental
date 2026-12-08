import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.reservation import ReservationStatus


class ReservationCreate(BaseModel):
    scooter_id: uuid.UUID


class ReservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    scooter_id: uuid.UUID
    status: ReservationStatus
    expires_at: datetime
    closed_at: datetime | None
    created_at: datetime
