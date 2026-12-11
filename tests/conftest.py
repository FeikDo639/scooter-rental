import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.db import SessionLocal, engine
from app.core.security import hash_password
from app.main import app
from app.models import Role, Scooter, ScooterStatus, User

TABLES = [
    "wallet_transactions",
    "fines",
    "wallets",
    "payments",
    "rides",
    "tariffs",
    "geo_zones",
    "idempotency_keys",
    "reservations",
    "scooter_status_log",
    "telemetry_events",
    "scooters",
    "users",
]


@pytest.fixture(scope="session", autouse=True)
def _migrate():
    assert "test" in engine.url.database, "Refusing to run tests against a non-test database"
    os.environ["ALEMBIC_DATABASE_URL"] = engine.url.render_as_string(hide_password=False)
    command.upgrade(Config("alembic.ini"), "head")
    yield


@pytest.fixture(autouse=True)
def _clean_db():
    yield
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _make_user(role: Role = Role.USER, password: str = "password123") -> User:
    with SessionLocal() as s:
        user = User(
            email=f"{uuid.uuid4().hex[:10]}@example.com",
            password_hash=hash_password(password, iterations=1000),
            full_name="Test User",
            role=role.value,
        )
        s.add(user)
        s.commit()
        return user


@pytest.fixture
def make_user():
    return _make_user


@pytest.fixture
def make_scooter():
    def _make(status: ScooterStatus = ScooterStatus.AVAILABLE, battery: int = 90) -> Scooter:
        with SessionLocal() as s:
            sc = Scooter(
                serial_number=f"SC-{uuid.uuid4().hex[:8].upper()}",
                model="Test Model",
                status=status.value,
                battery_level=battery,
                lat=43.24,
                lng=76.89,
            )
            s.add(sc)
            s.commit()
            return sc

    return _make


def auth_headers(client: TestClient, user: User, password: str = "password123") -> dict:
    r = client.post("/api/v1/auth/login", json={"email": user.email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def user_headers(client, make_user):
    return auth_headers(client, make_user())


@pytest.fixture
def admin_headers(client, make_user):
    return auth_headers(client, make_user(Role.ADMIN))