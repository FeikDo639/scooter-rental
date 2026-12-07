import uuid

from app.models import ScooterStatus

NEW = {"serial_number": "SC-NEW-1", "model": "Ninebot", "battery_level": 80, "lat": 43.2, "lng": 76.9}


def test_admin_creates_scooter(client, admin_headers):
    r = client.post("/api/v1/scooters", json=NEW, headers=admin_headers)
    assert r.status_code == 201
    assert r.json()["status"] == "AVAILABLE"
    dup = client.post("/api/v1/scooters", json=NEW, headers=admin_headers)
    assert dup.status_code == 409


def test_user_cannot_create_scooter(client, user_headers):
    assert client.post("/api/v1/scooters", json=NEW, headers=user_headers).status_code == 403


def test_create_validation(client, admin_headers):
    bad = {**NEW, "battery_level": 150, "lat": 100}
    assert client.post("/api/v1/scooters", json=bad, headers=admin_headers).status_code == 422


def test_list_filters_and_pagination(client, user_headers, make_scooter):
    make_scooter(battery=90)
    make_scooter(battery=10)
    make_scooter(status=ScooterStatus.MAINTENANCE, battery=95)

    r = client.get("/api/v1/scooters", headers=user_headers)
    assert r.json()["total"] == 3

    r = client.get("/api/v1/scooters", params={"status": "AVAILABLE", "min_battery": 50}, headers=user_headers)
    assert r.json()["total"] == 1 and r.json()["items"][0]["battery_level"] == 90

    r = client.get("/api/v1/scooters", params={"limit": 2, "offset": 2}, headers=user_headers)
    assert len(r.json()["items"]) == 1 and r.json()["total"] == 3


def test_get_scooter_404(client, user_headers, make_scooter):
    sc = make_scooter()
    assert client.get(f"/api/v1/scooters/{sc.id}", headers=user_headers).status_code == 200
    assert client.get(f"/api/v1/scooters/{uuid.uuid4()}", headers=user_headers).status_code == 404


def test_admin_update_scooter(client, admin_headers, make_scooter):
    sc = make_scooter()
    r = client.patch(f"/api/v1/scooters/{sc.id}", json={"battery_level": 33}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["battery_level"] == 33


def test_admin_status_change_and_rules(client, admin_headers, make_scooter):
    sc = make_scooter()
    r = client.post(f"/api/v1/scooters/{sc.id}/status", json={"status": "MAINTENANCE"}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["status"] == "MAINTENANCE"

    # RESERVED / IN_RIDE can only be set by their business flows
    r = client.post(f"/api/v1/scooters/{sc.id}/status", json={"status": "RESERVED"}, headers=admin_headers)
    assert r.status_code == 422

    busy = make_scooter(status=ScooterStatus.IN_RIDE)
    r = client.post(f"/api/v1/scooters/{busy.id}/status", json={"status": "OFFLINE"}, headers=admin_headers)
    assert r.status_code == 409
