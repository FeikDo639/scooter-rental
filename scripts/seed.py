"""Idempotent seed: admin, demo user, scooters, Almaty geo-zones, and default tariff."""

import random
from decimal import Decimal

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import GeoZone, Role, Scooter, ScooterStatus, Tariff, User, ZoneType
from app.services.zones import compute_bbox

ALMATY_CENTER = (43.2389, 76.8897)
MODELS = ["Ninebot Max G30", "Xiaomi Pro 2", "Segway E45"]

ALMATY_ZONES = [
    (
        "Almaty Center Parking",
        ZoneType.PARKING,
        [[43.20, 76.84], [43.20, 76.95], [43.28, 76.95], [43.28, 76.84], [43.20, 76.84]],
        None,
    ),
    (
        "Arbat Slow Zone",
        ZoneType.SLOW,
        [[43.258, 76.940], [43.258, 76.948], [43.263, 76.948], [43.263, 76.940], [43.258, 76.940]],
        10,
    ),
    (
        "Republic Square No-Parking",
        ZoneType.NO_PARKING,
        [[43.236, 76.943], [43.236, 76.948], [43.240, 76.948], [43.240, 76.943], [43.236, 76.943]],
        None,
    ),
    (
        "Kok-Tobe Forbidden",
        ZoneType.FORBIDDEN,
        [[43.225, 76.970], [43.225, 76.985], [43.236, 76.985], [43.236, 76.970], [43.225, 76.970]],
        None,
    ),
]


def upsert_user(db, email: str, password: str, name: str, role: Role) -> None:
    if db.scalar(select(User).where(User.email == email)) is None:
        db.add(User(email=email, password_hash=hash_password(password), full_name=name, role=role.value))


def main() -> None:
    s = get_settings()
    rnd = random.Random(42)
    with SessionLocal() as db:
        upsert_user(db, s.seed_admin_email, s.seed_admin_password, "Fleet Admin", Role.ADMIN)
        upsert_user(db, "rider@example.com", "rider12345", "Demo Rider", Role.USER)
        if db.scalar(select(Tariff).where(Tariff.name == "Standard Almaty")) is None:
            db.add(
                Tariff(
                    name="Standard Almaty",
                    unlock_fee=Decimal("100.00"),
                    per_minute=Decimal("35.00"),
                    pause_per_minute=Decimal("10.00"),
                    currency="KZT",
                    is_active=True,
                )
            )
        for i in range(1, 21):
            serial = f"SC-{i:04d}"
            if db.scalar(select(Scooter).where(Scooter.serial_number == serial)) is None:
                db.add(
                    Scooter(
                        serial_number=serial,
                        model=MODELS[i % len(MODELS)],
                        status=ScooterStatus.AVAILABLE.value if i % 7 else ScooterStatus.MAINTENANCE.value,
                        battery_level=rnd.randint(5, 100),
                        lat=round(ALMATY_CENTER[0] + rnd.uniform(-0.03, 0.03), 6),
                        lng=round(ALMATY_CENTER[1] + rnd.uniform(-0.04, 0.04), 6),
                    )
                )
        for name, ztype, poly, speed in ALMATY_ZONES:
            if db.scalar(select(GeoZone).where(GeoZone.name == name)) is None:
                min_lat, max_lat, min_lng, max_lng = compute_bbox(poly)
                db.add(
                    GeoZone(
                        name=name,
                        type=ztype.value,
                        polygon=poly,
                        speed_limit_kmh=speed,
                        min_lat=min_lat,
                        max_lat=max_lat,
                        min_lng=min_lng,
                        max_lng=max_lng,
                    )
                )
        db.commit()
    print("seed: done")


if __name__ == "__main__":
    main()