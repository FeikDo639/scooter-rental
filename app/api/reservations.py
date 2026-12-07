import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, IdempotencyKeyHeader
from app.core.errors import not_found
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import Role
from app.schemas.reservation import ReservationCreate, ReservationOut
from app.services import reservation_service
from app.services.idempotency import run_idempotent

router = APIRouter(prefix="/api/v1/reservations", tags=["reservations"])


def _idempotent_response(status: int, body: dict, replayed: bool) -> JSONResponse:
    headers = {"Idempotent-Replayed": "true"} if replayed else {}
    return JSONResponse(status_code=status, content=body, headers=headers)


@router.post("", response_model=ReservationOut, status_code=201)
def create_reservation(
    body: ReservationCreate, request: Request, db: DbSession, user: CurrentUser, idem_key: IdempotencyKeyHeader = None
) -> JSONResponse:
    def handler():
        r = reservation_service.create_reservation(db, user.id, body.scooter_id)
        return 201, ReservationOut.model_validate(r).model_dump()

    status, payload, replayed = run_idempotent(
        db, user_id=user.id, key=idem_key, method="POST", path=request.url.path,
        payload=body.model_dump(), handler=handler,
    )
    return _idempotent_response(status, payload, replayed)


@router.post("/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(
    reservation_id: uuid.UUID, request: Request, db: DbSession, user: CurrentUser,
    idem_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    def handler():
        r = reservation_service.cancel_reservation(
            db, reservation_id, actor_id=user.id, is_admin=user.role == Role.ADMIN.value
        )
        return 200, ReservationOut.model_validate(r).model_dump()

    status, payload, replayed = run_idempotent(
        db, user_id=user.id, key=idem_key, method="POST", path=request.url.path, payload={}, handler=handler,
    )
    return _idempotent_response(status, payload, replayed)


@router.get("", response_model=list[ReservationOut])
def my_reservations(
    db: DbSession,
    user: CurrentUser,
    status: Annotated[ReservationStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Reservation]:
    q = select(Reservation).where(Reservation.user_id == user.id)
    if status is not None:
        q = q.where(Reservation.status == status.value)
    return db.scalars(q.order_by(Reservation.created_at.desc()).limit(limit).offset(offset)).all()


@router.get("/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: uuid.UUID, db: DbSession, user: CurrentUser) -> Reservation:
    r = db.get(Reservation, reservation_id)
    if r is None or (r.user_id != user.id and user.role != Role.ADMIN.value):
        raise not_found("Reservation")
    return r
