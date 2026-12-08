from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.geo_zone import GeoZone, ZoneType


def compute_bbox(polygon: list[list[float]]) -> tuple[float, float, float, float]:
    lats = [p[0] for p in polygon]
    lngs = [p[1] for p in polygon]
    return min(lats), max(lats), min(lngs), max(lngs)


def _point_on_segment(lat: float, lng: float, a: list[float], b: list[float], eps: float = 1e-12) -> bool:
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    cross = (lat - ax) * (by - ay) - (lng - ay) * (bx - ax)
    if abs(cross) > eps:
        return False
    return (min(ax, bx) - eps <= lat <= max(ax, bx) + eps) and (min(ay, by) - eps <= lng <= max(ay, by) + eps)


def point_in_polygon(lat: float, lng: float, polygon: list[list[float]]) -> bool:
    """Ray-casting algorithm. Points on edges or vertices count as inside."""
    if len(polygon) < 4:
        return False
    inside = False
    for i in range(len(polygon) - 1):
        a = polygon[i]
        b = polygon[i + 1]
        if _point_on_segment(lat, lng, a, b):
            return True
        lat1, lng1 = a[0], a[1]
        lat2, lng2 = b[0], b[1]
        intersects = (lng1 > lng) != (lng2 > lng)
        if intersects:
            intersect_lat = (lat2 - lat1) * (lng - lng1) / (lng2 - lng1) + lat1
            if lat < intersect_lat:
                inside = not inside
    return inside


def zones_containing_point(db: Session, lat: float, lng: float) -> list[GeoZone]:
    candidates = db.scalars(
        select(GeoZone).where(
            GeoZone.is_active.is_(True),
            GeoZone.min_lat <= lat,
            GeoZone.max_lat >= lat,
            GeoZone.min_lng <= lng,
            GeoZone.max_lng >= lng,
        )
    ).all()
    return [z for z in candidates if point_in_polygon(lat, lng, z.polygon)]


def is_parking_allowed(zones: list[GeoZone]) -> bool:
    types = {z.type for z in zones}
    if ZoneType.NO_PARKING.value in types or ZoneType.FORBIDDEN.value in types:
        return False
    return ZoneType.PARKING.value in types


def validate_ride_end(db: Session, lat: float, lng: float) -> None:
    matching = zones_containing_point(db, lat, lng)
    types = {z.type for z in matching}
    if ZoneType.NO_PARKING.value in types or ZoneType.FORBIDDEN.value in types:
        raise AppError(409, "parking_not_allowed", "Cannot end ride in a NO_PARKING or FORBIDDEN zone")
    if ZoneType.PARKING.value not in types:
        raise AppError(409, "parking_not_allowed", "Ride must end inside an active PARKING zone")