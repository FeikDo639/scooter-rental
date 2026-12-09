import uuid
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class TelemetryIn(BaseModel):
    # The device may send its own event_id: then a retried request is deduplicated end-to-end.
    event_id: uuid.UUID | None = None
    scooter_id: uuid.UUID
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    battery_level: int = Field(ge=0, le=100)
    speed_kmh: float = Field(default=0, ge=0, le=100)
    # Must carry a timezone (e.g. ...Z). Defaults to the time the server received the ping.
    recorded_at: AwareDatetime | None = None


class TelemetryAccepted(BaseModel):
    event_id: uuid.UUID
    status: str = "queued"


class TelemetryEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: uuid.UUID
    scooter_id: uuid.UUID
    lat: float
    lng: float
    battery_level: int
    speed_kmh: float
    recorded_at: datetime
    received_at: datetime