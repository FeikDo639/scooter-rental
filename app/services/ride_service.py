"""Ride lifecycle and tariffication logic with pessimistic row locks and zone validation."""

import math
import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, not_found
from app.models.reservation import Reservation, ReservationStatus
from app.models.ride import Payment, PaymentStatus, Ride, RideStatus, Tariff
from app.models.scooter import Scooter, ScooterStatus
from app.services import wallet_service, zones
from app.services.reservation_service import expire_if_overdue
from app.services.scooter_state import transition


def _now() -> datetime:
    return datetime.now(UTC)


def calculate_price(started_at: datetime, ended_at: datetime, unlock_fee: Decimal, per_minute: Decimal) -> Decimal:
    """price = unlock_fee + ceil(minutes) * per_minute, rounded to 2 decimal places."""
    seconds = max(0.0, (ended_at - started_at).total_seconds())
    billable_minutes = math.ceil(seconds / 60.0)
    total = unlock_fee + Decimal(billable_minutes) * per_minute
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))))


def _active_tariff(db: Session) -> Tariff:
    tariff = db.scalar(
        select(Tariff)
        .where(Tariff.is_active.is_(True), Tariff.valid_from <= _now())
        .order_by(Tariff.valid_from.desc(), Tariff.created_at.desc())
    )
    if tariff is None:
        raise AppError(409, "no_active_tariff", "No active tariff available")
    return tariff


def _lock_scooter(db: Session, scooter_id: uuid.UUID) -> Scooter:
    scooter = db.scalar(select(Scooter).where(Scooter.id == scooter_id).with_for_update())
    if scooter is None:
        raise not_found("Scooter")
    return scooter


def start_ride(db: Session, user_id: uuid.UUID, scooter_id: uuid.UUID) -> Ride:
    active_ride = db.scalar(
        select(Ride).where(Ride.user_id == user_id, Ride.status == RideStatus.ACTIVE.value).with_for_update()
    )
    if active_ride is not None:
        raise AppError(409, "active_ride_exists", "User already has an active ride")
    wallet_service.ensure_can_start_ride(db, user_id)

    scooter = _lock_scooter(db, scooter_id)
    user_res = db.scalar(
        select(Reservation)
        .where(Reservation.user_id == user_id, Reservation.status == ReservationStatus.ACTIVE.value)
        .with_for_update()
    )

    reservation_id: uuid.UUID | None = None
    if user_res is not None and not expire_if_overdue(db, user_res):
        if user_res.scooter_id != scooter.id:
            raise AppError(409, "active_reservation_exists", "Cancel your active reservation on another scooter first")
        user_res.status = ReservationStatus.CONVERTED.value
        user_res.closed_at = _now()
        reservation_id = user_res.id
        transition(db, scooter, ScooterStatus.IN_RIDE, reason="ride_started", actor_user_id=user_id)
    else:
        if scooter.status == ScooterStatus.RESERVED.value:
            held = db.scalar(
                select(Reservation)
                .where(Reservation.scooter_id == scooter.id, Reservation.status == ReservationStatus.ACTIVE.value)
                .with_for_update()
            )
            if held is not None:
                expire_if_overdue(db, held)
        if scooter.status != ScooterStatus.AVAILABLE.value:
            raise AppError(409, "scooter_unavailable", f"Scooter is {scooter.status}")
        min_bat = get_settings().min_battery_to_reserve
        if scooter.battery_level < min_bat:
            raise AppError(409, "battery_too_low", f"Battery below {min_bat}%")
        transition(db, scooter, ScooterStatus.IN_RIDE, reason="ride_started", actor_user_id=user_id)

    tariff = _active_tariff(db)
    ride = Ride(
        user_id=user_id,
        scooter_id=scooter.id,
        tariff_id=tariff.id,
        reservation_id=reservation_id,
        status=RideStatus.ACTIVE.value,
        unlock_fee_snapshot=tariff.unlock_fee,
        per_minute_snapshot=tariff.per_minute,
        currency=tariff.currency,
        started_at=_now(),
        start_lat=scooter.lat,
        start_lng=scooter.lng,
    )
    db.add(ride)
    try:
        db.flush()
    except IntegrityError as exc:
        raise AppError(409, "ride_conflict", "Conflicting active ride") from exc
    return ride


def end_ride(
    db: Session,
    ride_id: uuid.UUID,
    actor_id: uuid.UUID,
    is_admin: bool,
    lat: float,
    lng: float,
) -> tuple[Ride, Payment]:
    ride = db.scalar(select(Ride).where(Ride.id == ride_id).with_for_update())
    if ride is None or (ride.user_id != actor_id and not is_admin):
        raise not_found("Ride")
    if ride.status != RideStatus.ACTIVE.value:
        raise AppError(409, "ride_not_active", f"Ride is {ride.status}")

    zones.validate_ride_end(db, lat, lng)
    scooter = _lock_scooter(db, ride.scooter_id)

    ended_at = _now()
    price = calculate_price(ride.started_at, ended_at, ride.unlock_fee_snapshot, ride.per_minute_snapshot)
    distance = haversine_meters(ride.start_lat, ride.start_lng, lat, lng)

    ride.status = RideStatus.FINISHED.value
    ride.ended_at = ended_at
    ride.end_lat = lat
    ride.end_lng = lng
    ride.distance_m = distance
    ride.price_total = price

    scooter.lat = lat
    scooter.lng = lng
    transition(db, scooter, ScooterStatus.AVAILABLE, reason="ride_ended", actor_user_id=actor_id)

    payment = Payment(
        ride_id=ride.id,
        amount=price,
        currency=ride.currency,
        status=PaymentStatus.PAID.value,
    )
    db.add(payment)
    db.flush()
    # The ride owner pays from the wallet (also when an admin ends the ride); the balance may go negative.
    wallet_service.charge_ride(db, ride.user_id, ride.id, price)
    return ride, payment