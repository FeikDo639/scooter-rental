import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, IdempotencyKeyHeader
from app.core.errors import not_found
from app.models.ride import Payment, Ride, RideStatus
from app.models.user import Role
from app.schemas.ride import PaymentOut, RideDetailOut, RideEndRequest, RideOut, RideStartRequest
from app.services import ride_service
from app.services.idempotency import run_idempotent

router = APIRouter(prefix="/api/v1/rides", tags=["rides"])


def _idempotent_response(status_code: int, body: dict, replayed: bool) -> JSONResponse:
    headers = {"Idempotent-Replayed": "true"} if replayed else {}
    return JSONResponse(status_code=status_code, content=body, headers=headers)


@router.post("/start", response_model=RideOut, status_code=201)
def start_ride(
    body: RideStartRequest,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    idem_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    """Start a ride (idempotent via Idempotency-Key). Converts user's active reservation if present."""

    def handler():
        ride = ride_service.start_ride(db, user.id, body.scooter_id)
        return 201, RideOut.model_validate(ride).model_dump(mode="json")

    status_code, payload, replayed = run_idempotent(
        db,
        user_id=user.id,
        key=idem_key,
        method="POST",
        path=request.url.path,
        payload=body.model_dump(),
        handler=handler,
    )
    return _idempotent_response(status_code, payload, replayed)


@router.post("/{ride_id}/end", response_model=RideDetailOut)
def end_ride(
    ride_id: uuid.UUID,
    body: RideEndRequest,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    idem_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    """End an active ride inside a valid PARKING zone, compute price, and record payment."""

    def handler():
        ride, payment = ride_service.end_ride(
            db,
            ride_id=ride_id,
            actor_id=user.id,
            is_admin=user.role == Role.ADMIN.value,
            lat=body.lat,
            lng=body.lng,
        )
        detail = RideDetailOut.model_validate(ride).model_copy(update={"payment": PaymentOut.model_validate(payment)})
        return 200, detail.model_dump(mode="json")

    status_code, payload, replayed = run_idempotent(
        db,
        user_id=user.id,
        key=idem_key,
        method="POST",
        path=request.url.path,
        payload=body.model_dump(),
        handler=handler,
    )
    return _idempotent_response(status_code, payload, replayed)


@router.get("", response_model=list[RideOut])
def list_my_rides(
    db: DbSession,
    user: CurrentUser,
    status: Annotated[RideStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Ride]:
    """List authenticated user's rides."""
    q = select(Ride).where(Ride.user_id == user.id)
    if status is not None:
        q = q.where(Ride.status == status.value)
    return list(db.scalars(q.order_by(Ride.started_at.desc()).limit(limit).offset(offset)).all())


@router.get("/{ride_id}", response_model=RideDetailOut)
def get_ride(ride_id: uuid.UUID, db: DbSession, user: CurrentUser) -> RideDetailOut:
    """Get ride details with payment (owner or admin)."""
    ride = db.get(Ride, ride_id)
    if ride is None or (ride.user_id != user.id and user.role != Role.ADMIN.value):
        raise not_found("Ride")
    payment = db.scalar(select(Payment).where(Payment.ride_id == ride.id))
    return RideDetailOut.model_validate(ride).model_copy(
        update={"payment": PaymentOut.model_validate(payment) if payment else None}
    )