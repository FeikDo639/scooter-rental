from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.services.ride_service import calculate_price, haversine_meters


def test_calculate_price_edge_cases():
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    unlock = Decimal("100.00")
    per_min = Decimal("35.00")

    assert calculate_price(t0, t0, unlock, per_min) == Decimal("100.00")
    assert calculate_price(t0, t0 + timedelta(seconds=59), unlock, per_min) == Decimal("135.00")
    assert calculate_price(t0, t0 + timedelta(seconds=60), unlock, per_min) == Decimal("135.00")
    assert calculate_price(t0, t0 + timedelta(seconds=61), unlock, per_min) == Decimal("170.00")
    assert calculate_price(t0 + timedelta(seconds=10), t0, unlock, per_min) == Decimal("100.00")


def test_haversine_meters():
    assert haversine_meters(43.24, 76.89, 43.24, 76.89) == 0
    dist = haversine_meters(43.2389, 76.8897, 43.2489, 76.8897)
    assert 1050 <= dist <= 1150