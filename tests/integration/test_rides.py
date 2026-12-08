import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app.models import Payment, Reservation, Ride, Scooter, ScooterStatus
from tests.conftest import auth_headers

TARIFFS_URL = "/api/v1/tariffs"
ZONES_URL = "/api/v1/zones"
RIDES_URL = "/api/v1/rides"
PARKING_POLY = [[43.20, 76.84], [43.20, 76.95], [43.28, 76.95], [43.28, 76.84], [43.20, 76.84]]
NO_PARK_POLY = [[43.23, 76.88], [43.23, 76.90], [43.25, 76.90], [43.25, 76.88], [43.23, 76.88]]


def _setup_tariff_and_zones(client, admin_headers):
    t = client.post(
        TARIFFS_URL,
        json={"name": "Standard", "unlock_fee": "100.00", "per_minute": "35.00"},
        headers=admin_headers,
    )
    assert t.status_code == 201, t.text
    z1 = client.post(ZONES_URL, json={"name": "Parking", "type": "PARKING", "polygon": PARKING_POLY}, headers=admin_headers)
    assert z1.status_code == 201
    z2 = client.post(
        ZONES_URL, json={"name": "NoPark", "type": "NO_PARKING", "polygon": NO_PARK_POLY}, headers=admin_headers
    )
    assert z2.status_code == 201
    return t.json()


def test_tariff_crud_and_rbac(client, admin_headers, user_headers):
    r_forbidden = client.post(
        TARIFFS_URL, json={"name": "UserTry", "unlock_fee": "50.00", "per_minute": "20.00"}, headers=user_headers
    )
    assert r_forbidden.status_code == 403

    r_create = client.post(
        TARIFFS_URL, json={"name": "Standard", "unlock_fee": "100.00", "per_minute": "35.00"}, headers=admin_headers
    )
    assert r_create.status_code == 201
    tid = r_create.json()["id"]

    r_dup = client.post(
        TARIFFS_URL, json={"name": "Standard", "unlock_fee": "100.00", "per_minute": "35.00"}, headers=admin_headers
    )
    assert r_dup.status_code == 409

    r_list = client.get(TARIFFS_URL, params={"is_active": True}, headers=user_headers)
    assert r_list.status_code == 200 and len(r_list.json()) == 1

    r_patch = client.patch(f"{TARIFFS_URL}/{tid}", json={"per_minute": "50.00"}, headers=admin_headers)
    assert r_patch.status_code == 200 and r_patch.json()["per_minute"] == "50.00"
    assert client.patch(f"{TARIFFS_URL}/{uuid.uuid4()}", json={"is_active": False}, headers=admin_headers).status_code == 404


def test_ride_lifecycle_snapshot_and_zone_validation(client, admin_headers, user_headers, make_scooter, db):
    tariff = _setup_tariff_and_zones(client, admin_headers)
    sc = make_scooter()

    start = client.post(
        f"{RIDES_URL}/start",
        json={"scooter_id": str(sc.id)},
        headers={**user_headers, "Idempotency-Key": "start-1"},
    )
    assert start.status_code == 201, start.text
    ride_id = start.json()["id"]
    assert db.get(Scooter, sc.id).status == "IN_RIDE"

    # Change tariff after ride started — snapshot must remain 100.00 / 35.00
    client.patch(f"{TARIFFS_URL}/{tariff['id']}", json={"unlock_fee": "999.00", "per_minute": "999.00"}, headers=admin_headers)

    # Cannot end ride in NO_PARKING zone
    bad_end = client.post(
        f"{RIDES_URL}/{ride_id}/end",
        json={"lat": 43.24, "lng": 76.89},
        headers={**user_headers, "Idempotency-Key": "end-bad"},
    )
    assert bad_end.status_code == 409 and bad_end.json()["error"]["code"] == "parking_not_allowed"

    # Valid PARKING zone
    good_end = client.post(
        f"{RIDES_URL}/{ride_id}/end",
        json={"lat": 43.21, "lng": 76.85},
        headers={**user_headers, "Idempotency-Key": "end-ok"},
    )
    assert good_end.status_code == 200, good_end.text
    data = good_end.json()
    assert data["status"] == "FINISHED"
    assert data["unlock_fee_snapshot"] == "100.00"
    assert data["payment"]["amount"] == data["price_total"]
    assert data["payment"]["status"] == "PAID"

    db.expire_all()
    assert db.get(Scooter, sc.id).status == "AVAILABLE"

    listed = client.get(RIDES_URL, params={"status": "FINISHED"}, headers=user_headers)
    assert listed.status_code == 200 and len(listed.json()) == 1
    detail = client.get(f"{RIDES_URL}/{ride_id}", headers=user_headers)
    assert detail.status_code == 200 and detail.json()["payment"]["id"] == data["payment"]["id"]

    again = client.post(f"{RIDES_URL}/{ride_id}/end", json={"lat": 43.21, "lng": 76.85}, headers=user_headers)
    assert again.status_code == 409


def test_start_ride_from_reservation_and_rules(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    sc1 = make_scooter()
    sc2 = make_scooter()
    low_sc = make_scooter(battery=5)

    res = client.post("/api/v1/reservations", json={"scooter_id": str(sc1.id)}, headers=user_headers)
    assert res.status_code == 201
    res_id = res.json()["id"]

    # Cannot start a different scooter while holding an active reservation
    r_other = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc2.id)}, headers=user_headers)
    assert r_other.status_code == 409 and r_other.json()["error"]["code"] == "active_reservation_exists"

    # Start the reserved scooter -> converts reservation
    r_ok = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc1.id)}, headers=user_headers)
    assert r_ok.status_code == 201 and r_ok.json()["reservation_id"] == res_id
    db.expire_all()
    assert db.get(Reservation, uuid.UUID(res_id)).status == "CONVERTED"

    # User already has an active ride
    r_double = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc2.id)}, headers=user_headers)
    assert r_double.status_code == 409 and r_double.json()["error"]["code"] == "active_ride_exists"

    # Low battery rejected for another user
    other_headers = auth_headers(client, client.app.dependency_overrides.get("unused") or _new_user_via_register(client))
    r_low = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(low_sc.id)}, headers=other_headers)
    assert r_low.status_code == 409 and r_low.json()["error"]["code"] == "battery_too_low"


def _new_user_via_register(client):
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    client.post("/api/v1/auth/register", json={"email": email, "password": "password123", "full_name": "Other"})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return type("U", (), {"email": email})()


def test_concurrent_start_same_scooter_only_one_wins(client, admin_headers, make_user, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    sc = make_scooter()
    tokens = [auth_headers(client, make_user()) for _ in range(8)]
    barrier = threading.Barrier(len(tokens))

    def attempt(hdrs):
        barrier.wait()
        return client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc.id)}, headers=hdrs).status_code

    with ThreadPoolExecutor(max_workers=len(tokens)) as pool:
        codes = list(pool.map(attempt, tokens))

    assert codes.count(201) == 1
    assert codes.count(409) == len(tokens) - 1
    assert db.scalar(select(func.count()).select_from(Ride).where(Ride.scooter_id == sc.id)) == 1


def test_concurrent_end_same_idempotency_key_one_payment(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    sc = make_scooter()
    ride_id = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc.id)}, headers=user_headers).json()["id"]

    hdrs = {**user_headers, "Idempotency-Key": "end-retry-key"}
    barrier = threading.Barrier(8)

    def attempt(_):
        barrier.wait()
        return client.post(f"{RIDES_URL}/{ride_id}/end", json={"lat": 43.21, "lng": 76.85}, headers=hdrs).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(attempt, range(8)))

    assert all(c == 200 for c in codes)
    assert db.scalar(select(func.count()).select_from(Payment).where(Payment.ride_id == uuid.UUID(ride_id))) == 1