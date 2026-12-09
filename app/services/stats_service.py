"""Admin dashboard numbers. "Today" means the current UTC day."""
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.reservation import Reservation
from app.models.ride import Payment, PaymentStatus, Ride, RideStatus
from app.models.scooter import Scooter, ScooterStatus


def get_admin_stats(db: Session) -> dict:
    now = datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    by_status = {s.value: 0 for s in ScooterStatus}  # every status is present, even with 0 scooters
    for status, count in db.execute(select(Scooter.status, func.count()).group_by(Scooter.status)):
        by_status[status] = count

    active_rides = db.scalar(select(func.count()).select_from(Ride).where(Ride.status == RideStatus.ACTIVE.value))
    reservations_today = db.scalar(
        select(func.count()).select_from(Reservation).where(Reservation.created_at >= day_start)
    )
    revenue = db.execute(
        select(Payment.currency, func.sum(Payment.amount))
        .where(Payment.status == PaymentStatus.PAID.value, Payment.created_at >= day_start)
        .group_by(Payment.currency)
    )

    return {
        "generated_at": now,
        "day_start_utc": day_start,
        "scooters_by_status": by_status,
        "active_rides": active_rides,
        "reservations_today": reservations_today,
        "revenue_today": {currency: total for currency, total in revenue},
    }