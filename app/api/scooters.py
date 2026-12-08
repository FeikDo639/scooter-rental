import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.core.errors import AppError, not_found
from app.models.scooter import Scooter, ScooterStatus
from app.schemas.scooter import ScooterCreate, ScooterOut, ScooterPage, ScooterStatusChange, ScooterUpdate
from app.services.scooter_state import transition

router = APIRouter(prefix="/api/v1/scooters", tags=["scooters"])


@router.get("", response_model=ScooterPage)
def list_scooters(
    db: DbSession,
    _: CurrentUser,
    status_: Annotated[ScooterStatus | None, Query(alias="status")] = None,
    min_battery: Annotated[int | None, Query(ge=0, le=100)] = None,
    model: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ScooterPage:
    q = select(Scooter)
    if status_ is not None:
        q = q.where(Scooter.status == status_.value)
    if min_battery is not None:
        q = q.where(Scooter.battery_level >= min_battery)
    if model:
        q = q.where(Scooter.model == model)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    items = db.scalars(q.order_by(Scooter.serial_number).limit(limit).offset(offset)).all()
    return ScooterPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/{scooter_id}", response_model=ScooterOut)
def get_scooter(scooter_id: uuid.UUID, db: DbSession, _: CurrentUser) -> Scooter:
    scooter = db.get(Scooter, scooter_id)
    if scooter is None:
        raise not_found("Scooter")
    return scooter


@router.post("", response_model=ScooterOut, status_code=status.HTTP_201_CREATED)
def create_scooter(body: ScooterCreate, db: DbSession, _: AdminUser) -> Scooter:
    scooter = Scooter(**body.model_dump(), status=ScooterStatus.AVAILABLE.value)
    db.add(scooter)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "serial_taken", "Scooter with this serial number already exists") from None
    return scooter


@router.patch("/{scooter_id}", response_model=ScooterOut)
def update_scooter(scooter_id: uuid.UUID, body: ScooterUpdate, db: DbSession, _: AdminUser) -> Scooter:
    scooter = db.scalar(select(Scooter).where(Scooter.id == scooter_id).with_for_update())
    if scooter is None:
        raise not_found("Scooter")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(scooter, field, value)
    db.commit()
    return scooter


@router.post("/{scooter_id}/status", response_model=ScooterOut)
def change_status(scooter_id: uuid.UUID, body: ScooterStatusChange, db: DbSession, admin: AdminUser) -> Scooter:
    """Admin-only manual transition (e.g. send to MAINTENANCE). RESERVED/IN_RIDE are owned by
    the reservation and ride flows and cannot be forced from here."""
    if body.status in (ScooterStatus.RESERVED, ScooterStatus.IN_RIDE):
        raise AppError(422, "status_not_manual", f"{body.status.value} can only be set by its business flow")
    scooter = db.scalar(select(Scooter).where(Scooter.id == scooter_id).with_for_update())
    if scooter is None:
        raise not_found("Scooter")
    if scooter.status in (ScooterStatus.RESERVED.value, ScooterStatus.IN_RIDE.value):
        raise AppError(409, "scooter_busy", f"Scooter is {scooter.status}; finish or cancel it first")
    transition(db, scooter, body.status, reason=body.reason, actor_user_id=admin.id)
    db.commit()
    return scooter
