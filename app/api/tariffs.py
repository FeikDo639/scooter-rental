import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.core.errors import AppError, not_found
from app.models.ride import Tariff
from app.schemas.ride import TariffCreate, TariffOut, TariffUpdate

router = APIRouter(prefix="/api/v1/tariffs", tags=["tariffs"])


@router.get("", response_model=list[TariffOut])
def list_tariffs(
    db: DbSession,
    _: CurrentUser,
    is_active: Annotated[bool | None, Query()] = None,
) -> list[Tariff]:
    """List tariffs ordered by valid_from descending."""
    q = select(Tariff)
    if is_active is not None:
        q = q.where(Tariff.is_active.is_(is_active))
    return list(db.scalars(q.order_by(Tariff.valid_from.desc())).all())


@router.post("", response_model=TariffOut, status_code=status.HTTP_201_CREATED)
def create_tariff(body: TariffCreate, db: DbSession, _: AdminUser) -> Tariff:
    """Create a new tariff (admin only)."""
    data = body.model_dump(exclude_none=True)
    tariff = Tariff(**data)
    db.add(tariff)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "tariff_name_taken", "Tariff with this name already exists") from None
    return tariff


@router.patch("/{tariff_id}", response_model=TariffOut)
def update_tariff(tariff_id: uuid.UUID, body: TariffUpdate, db: DbSession, _: AdminUser) -> Tariff:
    """Update tariff fields (admin only). Does not affect finished or active ride snapshots."""
    tariff = db.get(Tariff, tariff_id)
    if tariff is None:
        raise not_found("Tariff")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(tariff, field, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "tariff_name_taken", "Tariff with this name already exists") from None
    return tariff