"""Periodic maintenance jobs run by the worker every JOBS_INTERVAL_S seconds.

Every job works inside the caller's transaction (the caller commits), uses row locks with SKIP LOCKED
and re-checks the state under the lock, so several workers can run the same job at the same time safely.
Scooter status changes go through scooter_state.transition() only.
"""
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.models.reservation import Reservation, ReservationStatus
from app.models.scooter import Scooter, ScooterStatus
from app.services.reservation_service import expire_if_overdue
from app.services.scooter_state import transition

log = logging.getLogger("worker.jobs")

LOW_BATTERY_PERCENT = 10
OFFLINE_AFTER = timedelta(minutes=10)
BATCH = 200


def expire_overdue_reservations(db: Session) -> int:
    """ACTIVE reservations past expires_at -> EXPIRED, scooter RESERVED -> AVAILABLE."""
    overdue = db.scalars(
        select(Reservation)
        .where(Reservation.status == ReservationStatus.ACTIVE.value, Reservation.expires_at < datetime.now(UTC))
        .order_by(Reservation.expires_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all()
    return sum(1 for reservation in overdue if expire_if_overdue(db, reservation))


def flag_low_battery(db: Session) -> int:
    """AVAILABLE scooters with battery below LOW_BATTERY_PERCENT -> MAINTENANCE."""
    scooters = db.scalars(
        select(Scooter)
        .where(Scooter.status == ScooterStatus.AVAILABLE.value, Scooter.battery_level < LOW_BATTERY_PERCENT)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all()
    for scooter in scooters:
        transition(db, scooter, ScooterStatus.MAINTENANCE, reason="low_battery")
    return len(scooters)


def flag_silent_scooters(db: Session) -> int:
    """AVAILABLE scooters that reported before but sent nothing for OFFLINE_AFTER -> OFFLINE."""
    cutoff = datetime.now(UTC) - OFFLINE_AFTER
    scooters = db.scalars(
        select(Scooter)
        .where(
            Scooter.status == ScooterStatus.AVAILABLE.value,
            Scooter.last_seen_at.is_not(None),
            Scooter.last_seen_at < cutoff,
        )
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all()
    for scooter in scooters:
        transition(db, scooter, ScooterStatus.OFFLINE, reason="no_telemetry")
    return len(scooters)


JOBS: tuple[tuple[str, Callable[[Session], int]], ...] = (
    ("expired_reservations", expire_overdue_reservations),
    ("low_battery", flag_low_battery),
    ("offline", flag_silent_scooters),
)


def run_periodic_jobs() -> dict[str, int]:
    """Run every job in its own transaction; a failing job is logged and does not stop the others."""
    results: dict[str, int] = {}
    for name, job in JOBS:
        try:
            with SessionLocal() as db:
                results[name] = job(db)
                db.commit()
        except Exception:
            log.exception("periodic job %s failed", name)
    return results