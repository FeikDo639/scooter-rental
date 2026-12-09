import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.redis_client import get_redis
from app.models.scooter import Scooter
from app.models.telemetry import TelemetryEvent
from app.schemas.telemetry import TelemetryIn
from app.services import telemetry_service
from app.services.telemetry_processor import process_event
from app.worker import GROUP, consume_once, ensure_group

STREAM = get_settings().telemetry_stream
T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean_stream():
    r = get_redis()
    r.delete(STREAM)
    ensure_group(r)
    yield
    r.delete(STREAM)


def _publish(scooter_id, *, at=T0, battery=55, lat=43.30, event_id=None):
    return telemetry_service.publish_event(
        TelemetryIn(
            event_id=event_id, scooter_id=scooter_id, lat=lat, lng=76.95,
            battery_level=battery, speed_kmh=10, recorded_at=at,
        )
    )


def _run_worker(consumer="worker-1", claim_idle_ms=0):
    return consume_once(get_redis(), consumer, block_ms=1, claim_idle_ms=claim_idle_ms)


def _events(db) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(TelemetryEvent))


def _pending() -> int:
    return get_redis().xpending(STREAM, GROUP)["pending"]


def test_event_is_stored_and_scooter_updated(make_scooter, db):
    scooter = make_scooter(battery=90)
    _publish(scooter.id, at=T0, battery=55, lat=43.30)

    assert _run_worker() == ["stored"]

    assert _events(db) == 1
    s = db.get(Scooter, scooter.id)
    assert s.battery_level == 55
    assert s.lat == 43.30
    assert s.last_seen_at == T0
    assert _pending() == 0  # acknowledged after the commit


def test_duplicate_event_is_stored_once(make_scooter, db):
    scooter = make_scooter()
    event_id = uuid.uuid4()
    _publish(scooter.id, event_id=event_id)
    _publish(scooter.id, event_id=event_id)

    assert _run_worker() == ["stored", "duplicate"]
    assert _events(db) == 1


def test_out_of_order_event_does_not_overwrite_scooter(make_scooter, db):
    scooter = make_scooter()
    _publish(scooter.id, at=T0 + timedelta(seconds=60), battery=50)
    _publish(scooter.id, at=T0, battery=70)  # older ping arrives later

    assert _run_worker() == ["stored", "stale"]

    s = db.get(Scooter, scooter.id)
    assert s.battery_level == 50
    assert s.last_seen_at == T0 + timedelta(seconds=60)
    assert _events(db) == 2  # both pings stay in the history


def test_unknown_scooter_is_acked_and_dropped(db):
    _publish(uuid.uuid4())

    assert _run_worker() == ["unknown_scooter"]
    assert _events(db) == 0
    assert _pending() == 0


def test_invalid_message_is_acked_and_dropped(db):
    get_redis().xadd(STREAM, {"garbage": "1"})

    assert _run_worker() == ["invalid"]
    assert _events(db) == 0
    assert _pending() == 0


def test_unacked_message_is_redelivered_after_crash(make_scooter, db):
    scooter = make_scooter()
    _publish(scooter.id)

    # a worker receives the message and dies before processing it
    get_redis().xreadgroup(GROUP, "dead-worker", {STREAM: ">"}, count=10)
    assert _pending() == 1

    assert _run_worker("alive-worker") == ["stored"]
    assert _events(db) == 1
    assert _pending() == 0


def test_redelivery_after_commit_before_ack_creates_no_duplicate(make_scooter, db):
    scooter = make_scooter()
    _publish(scooter.id)

    # a worker commits to PostgreSQL but dies before XACK
    delivered = get_redis().xreadgroup(GROUP, "dead-worker", {STREAM: ">"}, count=10)
    fields = delivered[0][1][0][1]
    with SessionLocal() as s:
        assert process_event(s, fields) == "stored"
        s.commit()
    assert _pending() == 1

    assert _run_worker("alive-worker") == ["duplicate"]
    assert _events(db) == 1
    assert _pending() == 0