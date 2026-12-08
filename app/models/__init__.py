from app.models.base import Base
from app.models.idempotency import IdempotencyKey
from app.models.reservation import Reservation, ReservationStatus
from app.models.scooter import Scooter, ScooterStatus, ScooterStatusLog
from app.models.user import Role, User

# TODO(teammates): import new models here so Alembic autogenerate sees them
#   (Tariff, Ride, Payment, GeoZone, TelemetryEvent, ...)

__all__ = [
    "Base",
    "IdempotencyKey",
    "Reservation",
    "ReservationStatus",
    "Role",
    "Scooter",
    "ScooterStatus",
    "ScooterStatusLog",
    "User",
]
