import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import DbSession, bearer, get_current_user
from app.core.config import get_settings
from app.models.user import Role
from app.schemas.telemetry import TelemetryAccepted, TelemetryIn
from app.services import telemetry_service

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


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