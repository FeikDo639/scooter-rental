from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.db import SessionLocal
from app.models.reservation import Reservation, ReservationStatus
from app.models.scooter import Scooter, ScooterStatus, ScooterStatusLog
from app.services import periodic_jobs
from app.services.periodic_jobs import (
    expire_overdue_reservations,
    flag_low_battery,
    flag_silent_scooters,
    run_periodic_jobs,
)


def _call(job) -> int:
    with SessionLocal() as s:
        n = job(s)
        s.commit()
    return n


def _reservation(db, user, scooter, expires_in: timedelta) -> Reservation:
    now = datetime.now(UTC)
    r = Reservation(
        user_id=user.id,
        scooter_id=scooter.id,
        status=ReservationStatus.ACTIVE.value,
        created_at=now - timedelta(minutes=30),  # expires_at must be later than created_at (CHECK constraint)
        expires_at=now + expires_in,
    )
    db.add(r)
    db.commit()
    return r


def _set_last_seen(db, scooter, minutes_ago: int) -> None:
    db.execute(
        update(Scooter)
        .where(Scooter.id == scooter.id)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=minutes_ago))
    )
    db.commit()


def _status(db, scooter) -> str:
    db.expire_all()
    return db.get(Scooter, scooter.id).status


def _reasons(db, scooter) -> list[str]:
    db.expire_all()
    return list(db.scalars(select(ScooterStatusLog.reason).where(ScooterStatusLog.scooter_id == scooter.id)))


# ---------- reservation expiry ----------


def test_overdue_reservation_is_expired_and_scooter_released(make_user, make_scooter, db):
    scooter = make_scooter(ScooterStatus.RESERVED)
    res = _reservation(db, make_user(), scooter, expires_in=timedelta(minutes=-5))

    assert _call(expire_overdue_reservations) == 1

    db.expire_all()
    stored = db.get(Reservation, res.id)
    assert stored.status == ReservationStatus.EXPIRED.value
    assert stored.closed_at is not None
    assert _status(db, scooter) == "AVAILABLE"
    assert "reservation_expired" in _reasons(db, scooter)


def test_reservation_that_is_not_overdue_is_left_alone(make_user, make_scooter, db):
    scooter = make_scooter(ScooterStatus.RESERVED)
    res = _reservation(db, make_user(), scooter, expires_in=timedelta(minutes=5))

    assert _call(expire_overdue_reservations) == 0

    db.expire_all()
    assert db.get(Reservation, res.id).status == ReservationStatus.ACTIVE.value
    assert _status(db, scooter) == "RESERVED"


def test_expiry_skips_rows_locked_by_another_transaction(make_user, make_scooter, db):
    scooter = make_scooter(ScooterStatus.RESERVED)
    res = _reservation(db, make_user(), scooter, expires_in=timedelta(minutes=-5))

    with SessionLocal() as holder:
        holder.scalar(select(Reservation).where(Reservation.id == res.id).with_for_update())
        # another worker already holds the row lock: the job must skip it instead of waiting
        assert _call(expire_overdue_reservations) == 0
    # the lock is released when `holder` closes, the next cycle picks the reservation up
    assert _call(expire_overdue_reservations) == 1


# ---------- low battery ----------


def test_low_battery_available_scooter_goes_to_maintenance(make_scooter, db):
    low = make_scooter(ScooterStatus.AVAILABLE, battery=9)
    boundary = make_scooter(ScooterStatus.AVAILABLE, battery=10)
    in_ride = make_scooter(ScooterStatus.IN_RIDE, battery=5)
    reserved = make_scooter(ScooterStatus.RESERVED, battery=5)

    assert _call(flag_low_battery) == 1

    assert _status(db, low) == "MAINTENANCE"
    assert "low_battery" in _reasons(db, low)
    assert _status(db, boundary) == "AVAILABLE"  # 10 % is not below the threshold
    assert _status(db, in_ride) == "IN_RIDE"
    assert _status(db, reserved) == "RESERVED"


# ---------- offline ----------


def test_silent_scooter_goes_offline(make_scooter, db):
    silent = make_scooter()
    recent = make_scooter()
    never_reported = make_scooter()
    in_ride = make_scooter(ScooterStatus.IN_RIDE)
    _set_last_seen(db, silent, minutes_ago=11)
    _set_last_seen(db, recent, minutes_ago=5)
    _set_last_seen(db, in_ride, minutes_ago=30)

    assert _call(flag_silent_scooters) == 1

    assert _status(db, silent) == "OFFLINE"
    assert "no_telemetry" in _reasons(db, silent)
    assert _status(db, recent) == "AVAILABLE"
    assert _status(db, never_reported) == "AVAILABLE"  # never sent anything: not treated as silent
    assert _status(db, in_ride) == "IN_RIDE"


# ---------- all jobs together ----------


def test_run_periodic_jobs_runs_every_job(make_user, make_scooter, db):
    reserved = make_scooter(ScooterStatus.RESERVED)
    _reservation(db, make_user(), reserved, expires_in=timedelta(minutes=-5))
    make_scooter(ScooterStatus.AVAILABLE, battery=5)
    silent = make_scooter(ScooterStatus.AVAILABLE, battery=90)
    _set_last_seen(db, silent, minutes_ago=30)

    assert run_periodic_jobs() == {"expired_reservations": 1, "low_battery": 1, "offline": 1}


def test_failing_job_does_not_stop_the_others(make_scooter, db, monkeypatch):
    low = make_scooter(ScooterStatus.AVAILABLE, battery=5)

    def boom(_db):
        raise RuntimeError("job failed")

    monkeypatch.setattr(periodic_jobs, "JOBS", (("boom", boom), ("low_battery", flag_low_battery)))

    assert run_periodic_jobs() == {"low_battery": 1}
    assert _status(db, low) == "MAINTENANCE"