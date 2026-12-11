import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.deps import AdminUser, CurrentUser, DbSession, IdempotencyKeyHeader
from app.core.config import get_settings
from app.core.errors import not_found
from app.models.user import Role
from app.models.wallet import Fine, FineStatus
from app.schemas.wallet import FineCreate, FineOut
from app.services import fine_service
from app.services.idempotency import run_idempotent

router = APIRouter(prefix="/api/v1/fines", tags=["fines"])


def _respond(status_code: int, body: dict, replayed: bool) -> JSONResponse:
    headers = {"Idempotent-Replayed": "true"} if replayed else {}
    return JSONResponse(status_code=status_code, content=body, headers=headers)


@router.post("", response_model=FineOut, status_code=201)
def issue_fine(
    body: FineCreate,
    request: Request,
    db: DbSession,
    admin: AdminUser,
    idem_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    """Fine the rider of a finished ride whose scooter is in a NO_PARKING / FORBIDDEN zone (admin only)."""

    def handler():
        fine = fine_service.issue_parking_fine(
            db,
            admin_id=admin.id,
            ride_id=body.ride_id,
            lat=body.lat,
            lng=body.lng,
            amount=body.amount or get_settings().fine_no_parking_amount,
            reason=body.reason,
        )
        return 201, FineOut.model_validate(fine).model_dump(mode="json")

    return _respond(
        *run_idempotent(
            db,
            user_id=admin.id,
            key=idem_key,
            method="POST",
            path=request.url.path,
            payload=body.model_dump(),
            handler=handler,
        )
    )


@router.post("/{fine_id}/cancel", response_model=FineOut)
def cancel_fine(
    fine_id: uuid.UUID,
    request: Request,
    db: DbSession,
    admin: AdminUser,
    idem_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    """Cancel a fine and refund it to the wallet (admin only)."""

    def handler():
        fine = fine_service.cancel_fine(db, fine_id)
        return 200, FineOut.model_validate(fine).model_dump(mode="json")

    return _respond(
        *run_idempotent(
            db, user_id=admin.id, key=idem_key, method="POST", path=request.url.path, payload={}, handler=handler
        )
    )


@router.get("", response_model=list[FineOut])
def list_fines(
    db: DbSession,
    user: CurrentUser,
    status: Annotated[FineStatus | None, Query()] = None,
    user_id: Annotated[uuid.UUID | None, Query(description="Admin only: filter by user")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Fine]:
    """A user sees own fines; an admin sees all (optionally filtered by `user_id`)."""
    q = select(Fine)
    if user.role != Role.ADMIN.value:
        q = q.where(Fine.user_id == user.id)
    elif user_id is not None:
        q = q.where(Fine.user_id == user_id)
    if status is not None:
        q = q.where(Fine.status == status.value)
    return list(db.scalars(q.order_by(Fine.created_at.desc()).limit(limit).offset(offset)).all())


@router.get("/{fine_id}", response_model=FineOut)
def get_fine(fine_id: uuid.UUID, db: DbSession, user: CurrentUser) -> Fine:
    fine = db.get(Fine, fine_id)
    if fine is None or (fine.user_id != user.id and user.role != Role.ADMIN.value):
        raise not_found("Fine")
    return fine
