"""Parking fines.

A ride cannot be *ended* inside a NO_PARKING / FORBIDDEN zone (module 3 rejects it), so a fine covers the case where
the scooter is later found there: the rider parked in a PARKING zone and then rolled the scooter into a no-parking
area, or the device reports its real position after the ride. An operator (admin) issues the fine for a finished
ride; the server checks the point against the geo-zones itself, so a fine cannot be issued "by hand" for a point
that is not in a no-parking zone.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, not_found
from app.models.geo_zone import ZoneType
from app.models.ride import Ride, RideStatus
from app.models.scooter import Scooter
from app.models.wallet import Fine, FineStatus
from app.services import wallet_service, zones

_NO_PARKING_TYPES = (ZoneType.NO_PARKING.value, ZoneType.FORBIDDEN.value)


def issue_parking_fine(
    db: Session,
    *,
    admin_id: uuid.UUID,
    ride_id: uuid.UUID,
    lat: float | None,
    lng: float | None,
    amount: Decimal,
    reason: str | None,
) -> Fine:
    ride = db.scalar(select(Ride).where(Ride.id == ride_id).with_for_update())
    if ride is None:
        raise not_found("Ride")
    if ride.status != RideStatus.FINISHED.value:
        raise AppError(409, "ride_not_finished", "Only a finished ride can be fined")

    # The scooter was ridden by someone else after this ride -> this rider is not responsible for where it is now.
    later_ride = db.scalar(
        select(Ride.id).where(
            Ride.scooter_id == ride.scooter_id, Ride.id != ride.id, Ride.started_at >= ride.ended_at
        ).limit(1)
    )
    if later_ride is not None:
        raise AppError(409, "scooter_ridden_since", "The scooter has been ridden since this ride ended")

    if lat is None or lng is None:  # default: where the scooter is now (last telemetry position)
        scooter = db.get(Scooter, ride.scooter_id)
        lat, lng = scooter.lat, scooter.lng

    zone = next((z for z in zones.zones_containing_point(db, lat, lng) if z.type in _NO_PARKING_TYPES), None)
    if zone is None:
        raise AppError(409, "not_in_no_parking_zone", "The point is not inside an active NO_PARKING / FORBIDDEN zone")

    if db.scalar(select(Fine.id).where(Fine.ride_id == ride.id, Fine.status == FineStatus.CHARGED.value)):
        raise AppError(409, "fine_already_issued", "This ride already has a fine")

    fine = Fine(
        user_id=ride.user_id,
        ride_id=ride.id,
        zone_id=zone.id,
        lat=lat,
        lng=lng,
        amount=amount,
        currency=ride.currency,
        reason=reason or f"Parking in {zone.type} zone '{zone.name}'",
        status=FineStatus.CHARGED.value,
        issued_by=admin_id,
    )
    db.add(fine)
    try:
        db.flush()
    except IntegrityError as exc:  # uq_fines_ride_charged; normally prevented by the ride row lock above
        raise AppError(409, "fine_already_issued", "This ride already has a fine") from exc
    wallet_service.charge_fine(db, ride.user_id, fine.id, amount)
    return fine


def cancel_fine(db: Session, fine_id: uuid.UUID) -> Fine:
    """Cancel a charged fine; the money comes back as a new FINE_REFUND ledger row (the FINE row is kept)."""
    fine = db.scalar(select(Fine).where(Fine.id == fine_id).with_for_update())
    if fine is None:
        raise not_found("Fine")
    if fine.status != FineStatus.CHARGED.value:
        raise AppError(409, "fine_not_charged", f"Fine is {fine.status}")
    fine.status = FineStatus.CANCELLED.value
    fine.cancelled_at = datetime.now(UTC)
    wallet_service.refund_fine(db, fine.user_id, fine.id, fine.amount)
    db.flush()
    return fine
