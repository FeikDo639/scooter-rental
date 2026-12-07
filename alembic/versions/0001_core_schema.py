"""core schema: users, scooters, scooter_status_log, reservations, idempotency_keys

Revision ID: 0001
Revises:
Create Date: 2026-12-07
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def _ts(name: str, nullable: bool = False, default: bool = True) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable, server_default=sa.func.now() if default else None
    )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("email", name="users_email_key"),
        sa.CheckConstraint("role IN ('user','admin')", name="ck_users_role"),
    )

    op.create_table(
        "scooters",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("serial_number", sa.String(64), nullable=False),
        sa.Column("model", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("battery_level", sa.Integer, nullable=False),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("lng", sa.Float, nullable=False),
        _ts("last_seen_at", nullable=True, default=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("serial_number", name="scooters_serial_number_key"),
        sa.CheckConstraint(
            "status IN ('AVAILABLE','RESERVED','IN_RIDE','MAINTENANCE','OFFLINE')", name="ck_scooters_status"
        ),
        sa.CheckConstraint("battery_level BETWEEN 0 AND 100", name="ck_scooters_battery"),
        sa.CheckConstraint("lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="ck_scooters_coords"),
    )
    op.create_index("ix_scooters_status_battery", "scooters", ["status", "battery_level"])

    op.create_table(
        "scooter_status_log",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("scooter_id", UUID, sa.ForeignKey("scooters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", sa.String(16), nullable=False),
        sa.Column("to_status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("actor_user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_status_log_scooter_created", "scooter_status_log", ["scooter_id", "created_at"])

    op.create_table(
        "reservations",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("scooter_id", UUID, sa.ForeignKey("scooters.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        _ts("expires_at", default=False),
        _ts("closed_at", nullable=True, default=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "status IN ('ACTIVE','CANCELLED','EXPIRED','CONVERTED')", name="ck_reservations_status"
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_reservations_expiry"),
    )
    op.create_index(
        "uq_reservations_active_user", "reservations", ["user_id"], unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "uq_reservations_active_scooter", "reservations", ["scooter_id"], unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index("ix_reservations_status_expires", "reservations", ["status", "expires_at"])

    op.create_table(
        "idempotency_keys",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("path", sa.String(255), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer, nullable=True),
        sa.Column("response_body", postgresql.JSONB, nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("user_id", "key", name="uq_idempotency_user_key"),
    )


def downgrade() -> None:
    op.drop_table("idempotency_keys")
    op.drop_index("ix_reservations_status_expires", table_name="reservations")
    op.drop_index("uq_reservations_active_scooter", table_name="reservations")
    op.drop_index("uq_reservations_active_user", table_name="reservations")
    op.drop_table("reservations")
    op.drop_index("ix_status_log_scooter_created", table_name="scooter_status_log")
    op.drop_table("scooter_status_log")
    op.drop_index("ix_scooters_status_battery", table_name="scooters")
    op.drop_table("scooters")
    op.drop_table("users")
