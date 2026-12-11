from decimal import Decimal
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Scooter Rental API"
    database_url: str = "postgresql+psycopg://scooter:scooter_dev_pw@localhost:5432/scooter"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "change-me-dev-secret-at-least-32-chars-long"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    password_hash_iterations: int = 120_000

    reservation_ttl_minutes: int = 10
    min_battery_to_reserve: int = 15
    telemetry_api_key: str = "dev-device-key-change-me"
    telemetry_stream: str = "telemetry"
    telemetry_stream_maxlen: int = 100_000

    fine_no_parking_amount: Decimal = Decimal("2000.00")
    wallet_max_topup: Decimal = Decimal("500000.00")

    seed_admin_email: str = "admin@example.com"
    seed_admin_password: str = "admin12345"


@lru_cache
def get_settings() -> Settings:
    return Settings()
