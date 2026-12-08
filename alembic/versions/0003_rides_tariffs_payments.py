"""rides, tariffs, and payments tables

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "tariffs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("unlock_fee", sa.Numeric(10, 2), nullable=False),
        sa.Column("per_minute", sa.Numeric(10, 2), nullable=False),
        sa.Column("pause_per_minute", sa.Numeric(10, 2), nullable=False, server_default=sa.text("0.00")),
        sa.Column("currency", sa.String(8), nullable=False, server_default=sa.text("'KZT'")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name", name="tariffs_name_key"),
        sa.CheckConstraint("unlock_fee >= 0", name="ck_tariffs_unlock_fee"),
        sa.CheckConstraint("per_minute >= 0", name="ck_tariffs_per_minute"),
        sa.CheckConstraint("pause_per_minute >= 0", name="ck_tariffs_pause_per_minute"),
    )
    op.create_index("ix_tariffs_active_valid", "tariffs", ["is_active", "valid_from"])

    op.create_table(
        "rides",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("scooter_id", UUID, sa.ForeignKey("scooters.id"), nullable=False),
        sa.Column("tariff_id", UUID, sa.ForeignKey("tariffs.id"), nullable=False),
        sa.Column("reservation_id", UUID, sa.ForeignKey("reservations.id"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("unlock_fee_snapshot", sa.Numeric(10, 2), nullable=False),
        sa.Column("per_minute_snapshot", sa.Numeric(10, 2), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("start_lat", sa.Float, nullable=False),
        sa.Column("start_lng", sa.Float, nullable=False),
        sa.Column("end_lat", sa.Float, nullable=True),
        sa.Column("end_lng", sa.Float, nullable=True),
        sa.Column("distance_m", sa.Integer, nullable=True),
        sa.Column("price_total", sa.Numeric(10, 2), nullable=True),
        sa.CheckConstraint("status IN ('ACTIVE','FINISHED')", name="ck_rides_status"),
        sa.CheckConstraint("price_total IS NULL OR price_total >= 0", name="ck_rides_price_total"),
        sa.CheckConstraint("distance_m IS NULL OR distance_m >= 0", name="ck_rides_distance_m"),
    )
    op.create_index(
        "uq_rides_active_user", "rides", ["user_id"], unique=True, postgresql_where=sa.text("status = 'ACTIVE'")
    )
    op.create_index(
        "uq_rides_active_scooter", "rides", ["scooter_id"], unique=True, postgresql_where=sa.text("status = 'ACTIVE'")
    )
    op.create_index("ix_rides_user_started", "rides", ["user_id", "started_at"])

    op.create_table(
        "payments",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("ride_id", UUID, sa.ForeignKey("rides.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("ride_id", name="payments_ride_id_key"),
        sa.CheckConstraint("status IN ('PENDING','PAID','FAILED')", name="ck_payments_status"),
        sa.CheckConstraint("amount >= 0", name="ck_payments_amount"),
    )


def downgrade() -> None:
    op.drop_table("payments")
    op.drop_index("ix_rides_user_started", table_name="rides")
    op.drop_index("uq_rides_active_scooter", table_name="rides")
    op.drop_index("uq_rides_active_user", table_name="rides")
    op.drop_table("rides")
    op.drop_index("ix_tariffs_active_valid", table_name="tariffs")
    op.drop_table("tariffs")