"""Apply ONE telemetry message to PostgreSQL. Called by the worker, easy to test without Redis."""
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.scooter import Scooter
from app.models.telemetry import TelemetryEvent


def process_event(db: Session, fields: dict[str, str]) -> str:
    """The caller commits. Returns an outcome label:
    stored | stale | duplicate | unknown_scooter | invalid."""
    try:
        event_id = uuid.UUID(fields["event_id"])
        scooter_id = uuid.UUID(fields["scooter_id"])
        lat = float(fields["lat"])
        lng = float(fields["lng"])
        battery = int(fields["battery_level"])
        speed = float(fields["speed_kmh"])
        recorded_at = datetime.fromisoformat(fields["recorded_at"])
        received_at = datetime.fromisoformat(fields["received_at"])
    except (KeyError, ValueError):
        return "invalid"
    if (
        recorded_at.tzinfo is None
        or received_at.tzinfo is None
        or not (-90 <= lat <= 90 and -180 <= lng <= 180 and 0 <= battery <= 100 and speed >= 0)
    ):
        return "invalid"

    # Row lock: serialises this update with reservations / rides / other workers touching the same scooter.
    scooter = db.scalar(select(Scooter).where(Scooter.id == scooter_id).with_for_update())
    if scooter is None:
        return "unknown_scooter"

    inserted_id = db.execute(
        insert(TelemetryEvent)
        .values(
            event_id=event_id,
            scooter_id=scooter_id,
            lat=lat,
            lng=lng,
            battery_level=battery,
            speed_kmh=speed,
            recorded_at=recorded_at,
            received_at=received_at,
        )
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(TelemetryEvent.id)
    ).scalar()
    if inserted_id is None:
        return "duplicate"  # this event was already stored (re-delivery) -> nothing to do

    if scooter.last_seen_at is not None and recorded_at < scooter.last_seen_at:
        return "stale"  # out-of-order ping: kept in history, but must not overwrite newer scooter state

    scooter.lat = lat
    scooter.lng = lng
    scooter.battery_level = battery
    scooter.last_seen_at = recorded_at
    return "stored"