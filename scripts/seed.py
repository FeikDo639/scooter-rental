"""Idempotent seed: one admin, one demo user, scooters around Almaty. Safe to run on every start."""
import random

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import Role, Scooter, ScooterStatus, User

ALMATY_CENTER = (43.2389, 76.8897)
MODELS = ["Ninebot Max G30", "Xiaomi Pro 2", "Segway E45"]


def upsert_user(db, email: str, password: str, name: str, role: Role) -> None:
    if db.scalar(select(User).where(User.email == email)) is None:
        db.add(User(email=email, password_hash=hash_password(password), full_name=name, role=role.value))


def main() -> None:
    s = get_settings()
    rnd = random.Random(42)
    with SessionLocal() as db:
        upsert_user(db, s.seed_admin_email, s.seed_admin_password, "Fleet Admin", Role.ADMIN)
        upsert_user(db, "rider@example.com", "rider12345", "Demo Rider", Role.USER)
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
        db.commit()
    print("seed: done")


if __name__ == "__main__":
    main()
