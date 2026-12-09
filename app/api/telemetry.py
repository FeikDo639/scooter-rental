import hmac
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from app.api.deps import AdminUser, DbSession, bearer, get_current_user
from app.core.config import get_settings
from app.core.errors import not_found
from app.models.scooter import Scooter
from app.models.telemetry import TelemetryEvent
from app.models.user import Role
from app.schemas.telemetry import TelemetryAccepted, TelemetryEventOut, TelemetryIn
from app.services import telemetry_service

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])
scooter_router = APIRouter(prefix="/api/v1/scooters", tags=["telemetry"])


def telemetry_source(
    db: DbSession,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
) -> str:
    """Who is sending: a scooter device (shared API key header) or an admin (JWT)."""
    if x_device_key is not None:
        expected = get_settings().telemetry_api_key.encode()
        if hmac.compare_digest(x_device_key.encode(), expected):
            return "device"
    user = get_current_user(db, creds)  # raises 401 when the token is missing or invalid
    if user.role != Role.ADMIN.value:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin role or device key required")
    return "admin"


TelemetrySource = Annotated[str, Depends(telemetry_source)]


@router.post("", response_model=TelemetryAccepted, status_code=202)
def ingest_telemetry(body: TelemetryIn, _: TelemetrySource) -> TelemetryAccepted:
    event_id = telemetry_service.publish_event(body)
    return TelemetryAccepted(event_id=event_id)


@scooter_router.get("/{scooter_id}/telemetry", response_model=list[TelemetryEventOut])
def scooter_telemetry_history(
    scooter_id: uuid.UUID,
    db: DbSession,
    _: AdminUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[TelemetryEvent]:
    """Latest pings of one scooter, newest first (admin only: it is a location history)."""
    if db.get(Scooter, scooter_id) is None:
        raise not_found("Scooter")
    q = (
        select(TelemetryEvent)
        .where(TelemetryEvent.scooter_id == scooter_id)
        .order_by(TelemetryEvent.recorded_at.desc(), TelemetryEvent.id.desc())
        .limit(limit)
    )
    return list(db.scalars(q).all())