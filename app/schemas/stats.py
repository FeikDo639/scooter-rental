from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel


class AdminStats(BaseModel):
    generated_at: datetime
    day_start_utc: datetime
    scooters_by_status: dict[str, int]
    active_rides: int
    reservations_today: int
    revenue_today: dict[str, Decimal]  # PAID payments since day_start_utc, per currency