import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import get_settings
from app.core.redis_client import get_redis
from app.models.telemetry import TelemetryEvent
from app.worker import consume_once, ensure_group

SETTINGS = get_settings()
T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _url(scooter_id) -> str:
    return f"/api/v1/scooters/{scooter_id}/telemetry"


def _add_events(db, scooter, count: int) -> None:
    for i in range(count):
        db.add(
            TelemetryEvent(
                event_id=uuid.uuid4(),
                scooter_id=scooter.id,
                lat=43.2,
                lng=76.9,
                battery_level=90 - i,
                speed_kmh=10.0,
                recorded_at=T0 + timedelta(seconds=i),
            )
        )
    db.commit()


@pytest.fixture
def stream():
    r = get_redis()
    r.delete(SETTINGS.telemetry_stream)
    ensure_group(r)
    yield
    r.delete(SETTINGS.telemetry_stream)


def test_history_requires_auth(client, make_scooter):
    assert client.get(_url(make_scooter().id)).status_code == 401


def test_history_is_admin_only(client, make_scooter, user_headers):
    assert client.get(_url(make_scooter().id), headers=user_headers).status_code == 403


def test_history_of_unknown_scooter_is_404(client, admin_headers):
    assert client.get(_url(uuid.uuid4()), headers=admin_headers).status_code == 404


def test_history_is_newest_first_and_limited(client, admin_headers, make_scooter, db):
    scooter = make_scooter()
    _add_events(db, scooter, 5)

    r = client.get(_url(scooter.id), params={"limit": 3}, headers=admin_headers)

    assert r.status_code == 200, r.text
    assert [e["battery_level"] for e in r.json()] == [86, 87, 88]  # newest ping first


def test_history_contains_only_that_scooter(client, admin_headers, make_scooter, db):
    mine, other = make_scooter(), make_scooter()
    _add_events(db, mine, 2)
    _add_events(db, other, 3)

    r = client.get(_url(mine.id), headers=admin_headers)

    assert len(r.json()) == 2
    assert {e["scooter_id"] for e in r.json()} == {str(mine.id)}


@pytest.mark.parametrize("limit", [0, 501])
def test_invalid_limit_is_rejected(client, admin_headers, make_scooter, limit):
    r = client.get(_url(make_scooter().id), params={"limit": limit}, headers=admin_headers)
    assert r.status_code == 422


def test_ping_flows_from_api_through_worker_to_history(client, admin_headers, make_scooter, stream):
    scooter = make_scooter()
    body = {"scooter_id": str(scooter.id), "lat": 43.3, "lng": 76.95, "battery_level": 77, "speed_kmh": 5}
    sent = client.post("/api/v1/telemetry", json=body, headers={"X-Device-Key": SETTINGS.telemetry_api_key})
    assert sent.status_code == 202, sent.text

    assert consume_once(get_redis(), "test-worker", block_ms=1, claim_idle_ms=0) == ["stored"]

    history = client.get(_url(scooter.id), headers=admin_headers).json()
    assert len(history) == 1
    assert history[0]["battery_level"] == 77
    assert history[0]["event_id"] == sent.json()["event_id"]