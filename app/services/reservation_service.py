"""Reservation business logic. Concurrency strategy: pessimistic row locks.

create_reservation:
  1. SELECT scooter ... FOR UPDATE  -> serialises all requests for the same scooter
  2. check status == AVAILABLE and battery >= threshold
  3. scooter -> RESERVED, insert reservation(expires_at = now + TTL)
Partial unique indexes on reservations(user_id|scooter_id WHERE status='ACTIVE')
are the second line of defence if someone forgets the lock.
"""
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, not_found
from app.models.reservation import Reservation, ReservationStatus
from app.models.scooter import Scooter, ScooterStatus
from app.services.scooter_state import transition


def _now() -> datetime:
    return datetime.now(UTC)


def _lock_scooter(db: Session, scooter_id: uuid.UUID) -> Scooter:
    scooter = db.scalar(select(Scooter).where(Scooter.id == scooter_id).with_for_update())
    if scooter is None:
        raise not_found("Scooter")
    return scooter


def expire_if_overdue(db: Session, reservation: Reservation) -> bool:
    """Lazy expiry. Caller must hold a lock on the reservation. Returns True if it expired.
    The background worker (telemetry/workers module) should call this for every overdue row."""
    if reservation.status != ReservationStatus.ACTIVE.value or reservation.expires_at > _now():
        return False
    scooter = _lock_scooter(db, reservation.scooter_id)
    reservation.status = ReservationStatus.EXPIRED.value
    reservation.closed_at = _now()
    if scooter.status == ScooterStatus.RESERVED.value:
        transition(db, scooter, ScooterStatus.AVAILABLE, reason="reservation_expired")
    db.flush()
    return True


def _active_reservation_for_user(db: Session, user_id: uuid.UUID) -> Reservation | None:
    return db.scalar(
        select(Reservation)
        .where(Reservation.user_id == user_id, Reservation.status == ReservationStatus.ACTIVE.value)
        .with_for_update()
    )


def create_reservation(db: Session, user_id: uuid.UUID, scooter_id: uuid.UUID) -> Reservation:
    settings = get_settings()

    current = _active_reservation_for_user(db, user_id)
    if current is not None and not expire_if_overdue(db, current):
        raise AppError(409, "active_reservation_exists", "User already has an active reservation")

    scooter = _lock_scooter(db, scooter_id)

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
    if scooter.battery_level < settings.min_battery_to_reserve:
        raise AppError(409, "battery_too_low", f"Battery below {settings.min_battery_to_reserve}%")

    transition(db, scooter, ScooterStatus.RESERVED, reason="reserved", actor_user_id=user_id)
    now = _now()
    reservation = Reservation(
        user_id=user_id,
        scooter_id=scooter.id,
        status=ReservationStatus.ACTIVE.value,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.reservation_ttl_minutes),
    )
    db.add(reservation)
    try:
        db.flush()
    except IntegrityError as exc:  # partial unique index tripped
        raise AppError(409, "reservation_conflict", "Conflicting active reservation") from exc
    return reservation


def get_reservation_locked(db: Session, reservation_id: uuid.UUID) -> Reservation:
    reservation = db.scalar(select(Reservation).where(Reservation.id == reservation_id).with_for_update())
    if reservation is None:
        raise not_found("Reservation")
    return reservation


def cancel_reservation(db: Session, reservation_id: uuid.UUID, actor_id: uuid.UUID, is_admin: bool) -> Reservation:
    # Lock order scooter -> reservation, the same as create_reservation / start_ride use for a held reservation.
    # Locking the reservation first deadlocked with a parallel start_ride on the same scooter (found by the
    # load benchmark, docs/benchmarks). scooter_id never changes, so it is safe to read it without a lock.
    scooter_id = db.scalar(select(Reservation.scooter_id).where(Reservation.id == reservation_id))
    if scooter_id is None:
        raise not_found("Reservation")
    scooter = _lock_scooter(db, scooter_id)
    reservation = get_reservation_locked(db, reservation_id)
    if reservation.user_id != actor_id and not is_admin:
        raise not_found("Reservation")  # do not leak existence of other users' reservations
    if expire_if_overdue(db, reservation):
        raise AppError(409, "reservation_expired", "Reservation has already expired")
    if reservation.status != ReservationStatus.ACTIVE.value:
        raise AppError(409, "reservation_not_active", f"Reservation is {reservation.status}")

    reservation.status = ReservationStatus.CANCELLED.value
    reservation.closed_at = _now()
    transition(db, scooter, ScooterStatus.AVAILABLE, reason="reservation_cancelled", actor_user_id=actor_id)
    db.flush()
    return reservation
