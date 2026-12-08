"""Telemetry ingestion (fast, AP path): push the ping to a Redis Stream and return at once.
The worker (app/worker.py, next block) consumes the stream and writes PostgreSQL."""
import uuid
from datetime import UTC, datetime

import redis

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.redis_client import get_redis
from app.schemas.telemetry import TelemetryIn


def publish_event(data: TelemetryIn) -> uuid.UUID:
    settings = get_settings()
    now = datetime.now(UTC)
    event_id = data.event_id or uuid.uuid4()
    fields = {
        "event_id": str(event_id),
        "scooter_id": str(data.scooter_id),
        "lat": data.lat,
        "lng": data.lng,
        "battery_level": data.battery_level,
        "speed_kmh": data.speed_kmh,
        "recorded_at": (data.recorded_at or now).isoformat(),
        "received_at": now.isoformat(),
    }
    try:
        get_redis().xadd(settings.telemetry_stream, fields, maxlen=settings.telemetry_stream_maxlen, approximate=True)
    except redis.RedisError as exc:
        raise AppError(503, "telemetry_unavailable", "Telemetry queue is unavailable, retry later") from exc
    return event_id