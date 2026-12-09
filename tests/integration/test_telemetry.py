import uuid
from datetime import UTC, datetime

import pytest
import redis

from app.core.config import get_settings
from app.core.redis_client import get_redis

SETTINGS = get_settings()
URL = "/api/v1/telemetry"
DEVICE = {"X-Device-Key": SETTINGS.telemetry_api_key}


@pytest.fixture(autouse=True)
def _clean_stream():
    get_redis().delete(SETTINGS.telemetry_stream)
    yield
    get_redis().delete(SETTINGS.telemetry_stream)


def _event(**overrides) -> dict:
    body = {
        "scooter_id": str(uuid.uuid4()),
        "lat": 43.24,
        "lng": 76.89,
        "battery_level": 80,
        "speed_kmh": 12.5,
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    body.update(overrides)
    return body


def test_requires_credentials(client):
    assert client.post(URL, json=_event()).status_code == 401


def test_wrong_device_key_rejected(client):
    assert client.post(URL, json=_event(), headers={"X-Device-Key": "nope"}).status_code == 401


def test_regular_user_is_forbidden(client, user_headers):
    assert client.post(URL, json=_event(), headers=user_headers).status_code == 403


def test_device_key_accepted_and_event_queued(client):
    body = _event()
    r = client.post(URL, json=body, headers=DEVICE)
    assert r.status_code == 202, r.text

    messages = get_redis().xrange(SETTINGS.telemetry_stream)
    assert len(messages) == 1
    fields = messages[0][1]
    assert fields["event_id"] == r.json()["event_id"]
    assert fields["scooter_id"] == body["scooter_id"]
    assert fields["battery_level"] == "80"
    assert float(fields["speed_kmh"]) == 12.5


def test_admin_token_accepted(client, admin_headers):
    assert client.post(URL, json=_event(), headers=admin_headers).status_code == 202


def test_device_supplied_event_id_is_kept(client):
    event_id = str(uuid.uuid4())
    r = client.post(URL, json=_event(event_id=event_id), headers=DEVICE)
    assert r.status_code == 202
    assert r.json()["event_id"] == event_id


@pytest.mark.parametrize(
    "bad",
    [
        {"battery_level": 101},
        {"battery_level": -1},
        {"lat": 91},
        {"lng": 181},
        {"speed_kmh": -5},
        {"recorded_at": "2026-12-08T12:00:00"},  # no timezone
    ],
)
def test_invalid_payload_rejected(client, bad):
    r = client.post(URL, json=_event(**bad), headers=DEVICE)
    assert r.status_code == 422
    assert get_redis().xlen(SETTINGS.telemetry_stream) == 0


def test_redis_failure_returns_503(client, monkeypatch):
    class BrokenRedis:
        def xadd(self, *args, **kwargs):
            raise redis.ConnectionError("down")

    monkeypatch.setattr("app.services.telemetry_service.get_redis", lambda: BrokenRedis())
    r = client.post(URL, json=_event(), headers=DEVICE)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "telemetry_unavailable"