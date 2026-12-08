import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.core.errors import AppError, not_found
from app.models.geo_zone import GeoZone, ZoneType
from app.schemas.geo_zone import GeoZoneCreate, GeoZoneOut, GeoZoneUpdate, ZoneCheckOut
from app.services.zones import compute_bbox, is_parking_allowed, zones_containing_point

router = APIRouter(prefix="/api/v1/zones", tags=["zones"])


@router.get("", response_model=list[GeoZoneOut])
def list_zones(
    db: DbSession,
    _: CurrentUser,
    type_: Annotated[ZoneType | None, Query(alias="type")] = None,
    is_active: Annotated[bool | None, Query()] = None,
    min_lat: Annotated[float | None, Query(ge=-90, le=90)] = None,
    max_lat: Annotated[float | None, Query(ge=-90, le=90)] = None,
    min_lng: Annotated[float | None, Query(ge=-180, le=180)] = None,
    max_lng: Annotated[float | None, Query(ge=-180, le=180)] = None,
) -> list[GeoZone]:
    """List geo-zones with optional type, active status, and bounding-box filters."""
    q = select(GeoZone)
    if type_ is not None:
        q = q.where(GeoZone.type == type_.value)
    if is_active is not None:
        q = q.where(GeoZone.is_active.is_(is_active))
    if min_lat is not None:
        q = q.where(GeoZone.max_lat >= min_lat)
    if max_lat is not None:
        q = q.where(GeoZone.min_lat <= max_lat)
    if min_lng is not None:
        q = q.where(GeoZone.max_lng >= min_lng)
    if max_lng is not None:
        q = q.where(GeoZone.min_lng <= max_lng)
    return list(db.scalars(q.order_by(GeoZone.name)).all())


@router.get("/check", response_model=ZoneCheckOut)
def check_point(
    db: DbSession,
    _: CurrentUser,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lng: Annotated[float, Query(ge=-180, le=180)],
) -> ZoneCheckOut:
    """Return active geo-zones containing (lat, lng) and whether parking is allowed."""
    matched = zones_containing_point(db, lat, lng)
    return ZoneCheckOut(
        lat=lat,
        lng=lng,
        parking_allowed=is_parking_allowed(matched),
        zones=[GeoZoneOut.model_validate(z) for z in matched],
    )


@router.post("", response_model=GeoZoneOut, status_code=status.HTTP_201_CREATED)
def create_zone(body: GeoZoneCreate, db: DbSession, _: AdminUser) -> GeoZone:
    """Create a new geo-zone (admin only)."""
    min_lat, max_lat, min_lng, max_lng = compute_bbox(body.polygon)
    zone = GeoZone(
        name=body.name,
        type=body.type.value,
        polygon=body.polygon,
        speed_limit_kmh=body.speed_limit_kmh,
        min_lat=min_lat,
        max_lat=max_lat,
        min_lng=min_lng,
        max_lng=max_lng,
        is_active=body.is_active,
    )
    db.add(zone)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "zone_name_taken", "Geo-zone with this name already exists") from None
    return zone


@router.patch("/{zone_id}", response_model=GeoZoneOut)
def update_zone(zone_id: uuid.UUID, body: GeoZoneUpdate, db: DbSession, _: AdminUser) -> GeoZone:
    """Update geo-zone attributes or polygon (admin only)."""
    zone = db.get(GeoZone, zone_id)
    if zone is None:
        raise not_found("GeoZone")
    data = body.model_dump(exclude_unset=True)
    if "type" in data and data["type"] is not None:
        data["type"] = data["type"].value
    if "polygon" in data and data["polygon"] is not None:
        min_lat, max_lat, min_lng, max_lng = compute_bbox(data["polygon"])
        zone.min_lat = min_lat
        zone.max_lat = max_lat
        zone.min_lng = min_lng
        zone.max_lng = max_lng
    for field, value in data.items():
        setattr(zone, field, value)
    if zone.type == ZoneType.SLOW.value and zone.speed_limit_kmh is None:
        raise AppError(422, "speed_limit_required", "SLOW zone requires speed_limit_kmh")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "zone_name_taken", "Geo-zone with this name already exists") from None
    return zone


@router.delete("/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_zone(zone_id: uuid.UUID, db: DbSession, _: AdminUser) -> Response:
    """Delete a geo-zone (admin only)."""
    zone = db.get(GeoZone, zone_id)
    if zone is None:
        raise not_found("GeoZone")
    db.delete(zone)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)