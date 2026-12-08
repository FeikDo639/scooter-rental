import uuid

import pytest

from app.core.errors import AppError
from app.services import zones as zone_service

URL = "/api/v1/zones"
PARKING_POLY = [[43.20, 76.84], [43.20, 76.95], [43.28, 76.95], [43.28, 76.84], [43.20, 76.84]]
NO_PARK_POLY = [[43.23, 76.88], [43.23, 76.90], [43.25, 76.90], [43.25, 76.88], [43.23, 76.88]]
SMALL_POLY = [[43.21, 76.85], [43.21, 76.86], [43.22, 76.86], [43.22, 76.85], [43.21, 76.85]]


def test_zone_crud_filters_and_rbac(client, admin_headers, user_headers):
    res = client.post(URL, json={"name": "Center", "type": "PARKING", "polygon": PARKING_POLY}, headers=user_headers)
    assert res.status_code == 403

    res = client.post(URL, json={"name": "Center", "type": "PARKING", "polygon": PARKING_POLY}, headers=admin_headers)
    assert res.status_code == 201, res.text
    zid = res.json()["id"]

    dup = client.post(URL, json={"name": "Center", "type": "PARKING", "polygon": PARKING_POLY}, headers=admin_headers)
    assert dup.status_code == 409

    listed = client.get(
        URL,
        params={"type": "PARKING", "is_active": True, "min_lat": 43.21, "max_lat": 43.27, "min_lng": 76.85, "max_lng": 76.94},
        headers=user_headers,
    )
    assert listed.status_code == 200 and len(listed.json()) == 1

    patched = client.patch(
        f"{URL}/{zid}",
        json={"type": "SLOW", "speed_limit_kmh": 15, "polygon": SMALL_POLY, "is_active": False},
        headers=admin_headers,
    )
    assert patched.status_code == 200 and patched.json()["min_lat"] == 43.21

    bad_slow = client.patch(f"{URL}/{zid}", json={"speed_limit_kmh": None}, headers=admin_headers)
    assert bad_slow.status_code == 422

    assert client.patch(f"{URL}/{uuid.uuid4()}", json={"is_active": True}, headers=admin_headers).status_code == 404
    assert client.delete(f"{URL}/{zid}", headers=admin_headers).status_code == 204
    assert client.delete(f"{URL}/{zid}", headers=admin_headers).status_code == 404


def test_invalid_polygon_rejected(client, admin_headers):
    unclosed = [[43.20, 76.84], [43.20, 76.95], [43.28, 76.95], [43.28, 76.84]]
    r1 = client.post(URL, json={"name": "Bad1", "type": "PARKING", "polygon": unclosed}, headers=admin_headers)
    assert r1.status_code == 422

    bad_coords = [[95.0, 0.0], [95.0, 1.0], [96.0, 1.0], [95.0, 0.0]]
    r2 = client.post(URL, json={"name": "Bad2", "type": "PARKING", "polygon": bad_coords}, headers=admin_headers)
    assert r2.status_code == 422


def test_check_point_and_validate_ride_end(client, admin_headers, user_headers, db):
    client.post(URL, json={"name": "Center", "type": "PARKING", "polygon": PARKING_POLY}, headers=admin_headers)
    client.post(URL, json={"name": "Square", "type": "NO_PARKING", "polygon": NO_PARK_POLY}, headers=admin_headers)

    ok = client.get(f"{URL}/check", params={"lat": 43.21, "lng": 76.85}, headers=user_headers)
    assert ok.status_code == 200 and ok.json()["parking_allowed"] is True

    blocked = client.get(f"{URL}/check", params={"lat": 43.24, "lng": 76.89}, headers=user_headers)
    assert blocked.status_code == 200 and blocked.json()["parking_allowed"] is False

    zone_service.validate_ride_end(db, 43.21, 76.85)

    with pytest.raises(AppError) as err1:
        zone_service.validate_ride_end(db, 43.24, 76.89)
    assert err1.value.code == "parking_not_allowed"

    with pytest.raises(AppError) as err2:
        zone_service.validate_ride_end(db, 43.50, 77.10)
    assert err2.value.code == "parking_not_allowed"