import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.models.reservation import Reservation, ReservationStatus
from app.models.ride import Payment, PaymentStatus, Ride, RideStatus, Tariff
from app.models.scooter import ScooterStatus

URL = "/api/v1/admin/stats"


def _tariff(db) -> Tariff:
    t = Tariff(name=f"T-{uuid.uuid4().hex[:6]}", unlock_fee=Decimal("100.00"), per_minute=Decimal("35.00"))
    db.add(t)
    db.commit()
    return t


def _ride(db, user, scooter, tariff, status: RideStatus) -> Ride:
    ride = Ride(
        user_id=user.id,
        scooter_id=scooter.id,
        tariff_id=tariff.id,
        status=status.value,
        unlock_fee_snapshot=Decimal("100.00"),
        per_minute_snapshot=Decimal("35.00"),
        start_lat=43.2,
        start_lng=76.9,
    )
    db.add(ride)
    db.commit()
    return ride


def _payment(db, ride, amount: str, status=PaymentStatus.PAID, days_ago: int = 0) -> None:
    payment = Payment(ride_id=ride.id, amount=Decimal(amount), status=status.value)
    if days_ago:
        payment.created_at = datetime.now(UTC) - timedelta(days=days_ago)
    db.add(payment)
    db.commit()


def _reservation(db, user, scooter, days_ago: int = 0) -> None:
    created = datetime.now(UTC) - timedelta(days=days_ago)
    db.add(
        Reservation(
            user_id=user.id,
            scooter_id=scooter.id,
            status=ReservationStatus.CANCELLED.value,
            created_at=created,
            expires_at=created + timedelta(minutes=10),
        )
    )
    db.commit()


def test_stats_require_admin(client, user_headers):
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=user_headers).status_code == 403


def test_stats_on_empty_system(client, admin_headers):
    r = client.get(URL, headers=admin_headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scooters_by_status"] == {s.value: 0 for s in ScooterStatus}
    assert body["active_rides"] == 0
    assert body["reservations_today"] == 0
    assert body["revenue_today"] == {}


def test_stats_count_scooters_rides_reservations_and_revenue(client, admin_headers, make_user, make_scooter, db):
    free1, free2 = make_scooter(ScooterStatus.AVAILABLE), make_scooter(ScooterStatus.AVAILABLE)
    make_scooter(ScooterStatus.MAINTENANCE)
    riding = make_scooter(ScooterStatus.IN_RIDE)
    tariff = _tariff(db)
    u1, u2, u3, u4, u5 = (make_user() for _ in range(5))

    _ride(db, u1, riding, tariff, RideStatus.ACTIVE)
    _payment(db, _ride(db, u2, free1, tariff, RideStatus.FINISHED), "225.00")
    _payment(db, _ride(db, u3, free1, tariff, RideStatus.FINISHED), "100.00")
    _payment(db, _ride(db, u4, free2, tariff, RideStatus.FINISHED), "999.00", status=PaymentStatus.FAILED)
    _payment(db, _ride(db, u5, free2, tariff, RideStatus.FINISHED), "500.00", days_ago=2)  # not today

    _reservation(db, u1, free1)
    _reservation(db, u2, free2)
    _reservation(db, u3, free1, days_ago=2)  # not today

    r = client.get(URL, headers=admin_headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scooters_by_status"] == {"AVAILABLE": 2, "RESERVED": 0, "IN_RIDE": 1, "MAINTENANCE": 1, "OFFLINE": 0}
    assert body["active_rides"] == 1
    assert body["reservations_today"] == 2
    assert body["revenue_today"] == {"KZT": "325.00"}  # only PAID payments created today