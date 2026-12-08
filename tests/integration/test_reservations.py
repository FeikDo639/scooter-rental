import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.core.errors import AppError
from app.models import IdempotencyKey, Reservation, Scooter, ScooterStatus, ScooterStatusLog
from app.services import reservation_service
from app.services.idempotency import run_idempotent
from tests.conftest import auth_headers

URL = "/api/v1/reservations"


def test_reserve_and_cancel(client, user_headers, make_scooter, db):
    sc = make_scooter()
    r = client.post(URL, json={"scooter_id": str(sc.id)}, headers=user_headers)
    assert r.status_code == 201, r.text
    res = r.json()
    assert res["status"] == "ACTIVE"
    assert db.get(Scooter, sc.id).status == "RESERVED"

    r = client.post(f"{URL}/{res['id']}/cancel", headers=user_headers)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    db.expire_all()
    assert db.get(Scooter, sc.id).status == "AVAILABLE"
    log = db.scalars(select(ScooterStatusLog.reason).where(ScooterStatusLog.scooter_id == sc.id)).all()
    assert sorted(log) == ["reservation_cancelled", "reserved"]

    again = client.post(f"{URL}/{res['id']}/cancel", headers=user_headers)
    assert again.status_code == 409


def test_cannot_reserve_unavailable_or_low_battery(client, user_headers, make_scooter):
    r = client.post(URL, json={"scooter_id": str(make_scooter(ScooterStatus.MAINTENANCE).id)}, headers=user_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "scooter_unavailable"
    r = client.post(URL, json={"scooter_id": str(make_scooter(battery=5).id)}, headers=user_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "battery_too_low"
    r = client.post(URL, json={"scooter_id": str(uuid.uuid4())}, headers=user_headers)
    assert r.status_code == 404


def test_one_active_reservation_per_user(client, user_headers, make_scooter):
    assert client.post(URL, json={"scooter_id": str(make_scooter().id)}, headers=user_headers).status_code == 201
    r = client.post(URL, json={"scooter_id": str(make_scooter().id)}, headers=user_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "active_reservation_exists"


def test_other_user_cannot_see_or_cancel(client, make_user, make_scooter):
    a = auth_headers(client, make_user())
    b = auth_headers(client, make_user())
    res = client.post(URL, json={"scooter_id": str(make_scooter().id)}, headers=a).json()
    assert client.get(f"{URL}/{res['id']}", headers=b).status_code == 404
    assert client.post(f"{URL}/{res['id']}/cancel", headers=b).status_code == 404
    assert client.get(f"{URL}/{res['id']}", headers=a).status_code == 200
    assert len(client.get(URL, headers=a).json()) == 1
    assert client.get(URL, headers=b).json() == []


def test_expired_reservation_frees_scooter(client, make_user, make_scooter, db):
    a = auth_headers(client, make_user())
    b = auth_headers(client, make_user())
    sc = make_scooter()
    res = client.post(URL, json={"scooter_id": str(sc.id)}, headers=a).json()

    # Simulate TTL passing
    row = db.get(Reservation, uuid.UUID(res["id"]))
    row.created_at = datetime.now(UTC) - timedelta(minutes=30)
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()

    r = client.post(URL, json={"scooter_id": str(sc.id)}, headers=b)
    assert r.status_code == 201, r.text
    db.expire_all()
    assert db.get(Reservation, uuid.UUID(res["id"])).status == "EXPIRED"


def test_idempotent_retry_returns_same_reservation(client, user_headers, make_scooter, db):
    sc = make_scooter()
    key = str(uuid.uuid4())
    h = {**user_headers, "Idempotency-Key": key}
    first = client.post(URL, json={"scooter_id": str(sc.id)}, headers=h)
    second = client.post(URL, json={"scooter_id": str(sc.id)}, headers=h)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert db.scalar(select(func.count()).select_from(Reservation)) == 1


def test_idempotency_key_reuse_with_different_body(client, user_headers, make_scooter):
    h = {**user_headers, "Idempotency-Key": "same-key"}
    assert client.post(URL, json={"scooter_id": str(make_scooter().id)}, headers=h).status_code == 201
    r = client.post(URL, json={"scooter_id": str(make_scooter().id)}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "idempotency_key_reused"


def test_failed_request_does_not_store_key(client, user_headers, make_scooter, db):
    h = {**user_headers, "Idempotency-Key": "k-fail"}
    sc = make_scooter(battery=5)
    assert client.post(URL, json={"scooter_id": str(sc.id)}, headers=h).status_code == 409
    assert db.scalar(select(func.count()).select_from(IdempotencyKey)) == 0


# ---------------------------------------------------------------- concurrency / fault injection

def _parallel(n: int, fn):
    barrier = threading.Barrier(n)

    def run(i):
        barrier.wait()
        return fn(i)

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(run, range(n)))


def test_concurrent_reservations_same_scooter_only_one_wins(make_user, make_scooter):
    users = [make_user() for _ in range(10)]
    sc = make_scooter()

    def attempt(i):
        with SessionLocal() as s:
            try:
                reservation_service.create_reservation(s, users[i].id, sc.id)
                s.commit()
                return "ok"
            except AppError as e:
                s.rollback()
                return e.code

    results = _parallel(10, attempt)
    assert results.count("ok") == 1
    assert set(results) - {"ok"} == {"scooter_unavailable"}
    with SessionLocal() as s:
        assert s.get(Scooter, sc.id).status == "RESERVED"
        assert s.scalar(select(func.count()).select_from(Reservation)) == 1


def test_concurrent_retries_same_idempotency_key_execute_once(make_user, make_scooter):
    user = make_user()
    sc = make_scooter()

    def attempt(_):
        with SessionLocal() as s:
            def handler():
                r = reservation_service.create_reservation(s, user.id, sc.id)
                return 201, {"id": str(r.id)}

            status, body, replayed = run_idempotent(
                s, user_id=user.id, key="retry-storm", method="POST", path=URL,
                payload={"scooter_id": str(sc.id)}, handler=handler,
            )
            return status, body["id"], replayed

    results = _parallel(8, attempt)
    assert {r[0] for r in results} == {201}
    assert len({r[1] for r in results}) == 1, "all retries must see the same reservation"
    assert sum(1 for r in results if not r[2]) == 1, "handler must run exactly once"
    with SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(Reservation)) == 1
