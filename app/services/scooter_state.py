"""Scooter state machine — the single place that knows which transitions are legal.

Every module (reservations, rides, telemetry, admin) MUST change scooter status
through `transition()` so that rules and the audit log stay consistent.
"""
import uuid

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.scooter import Scooter, ScooterStatus, ScooterStatusLog

S = ScooterStatus

ALLOWED_TRANSITIONS: dict[ScooterStatus, frozenset[ScooterStatus]] = {
    S.AVAILABLE: frozenset({S.RESERVED, S.IN_RIDE, S.MAINTENANCE, S.OFFLINE}),
    S.RESERVED: frozenset({S.AVAILABLE, S.IN_RIDE}),
    S.IN_RIDE: frozenset({S.AVAILABLE, S.MAINTENANCE}),
    S.MAINTENANCE: frozenset({S.AVAILABLE, S.OFFLINE}),
    S.OFFLINE: frozenset({S.AVAILABLE, S.MAINTENANCE}),
}


def can_transition(current: ScooterStatus, target: ScooterStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def transition(
    db: Session,
    scooter: Scooter,
    target: ScooterStatus,
    reason: str,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    """Change status and write an audit row. Caller must hold a row lock
    (SELECT ... FOR UPDATE) on `scooter` and is responsible for commit."""
    current = ScooterStatus(scooter.status)
    if not can_transition(current, target):
        raise AppError(409, "invalid_transition", f"Scooter cannot go from {current.value} to {target.value}")
    scooter.status = target.value
    db.add(
        ScooterStatusLog(
            scooter_id=scooter.id,
            from_status=current.value,
            to_status=target.value,
            reason=reason,
            actor_user_id=actor_user_id,
        )
    )
