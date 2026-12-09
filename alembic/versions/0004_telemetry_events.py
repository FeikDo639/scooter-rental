"""telemetry_events table

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "telemetry_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("event_id", UUID, nullable=False),
        sa.Column("scooter_id", UUID, sa.ForeignKey("scooters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("lng", sa.Float, nullable=False),
        sa.Column("battery_level", sa.Integer, nullable=False),
        sa.Column("speed_kmh", sa.Float, nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("event_id", name="telemetry_events_event_id_key"),
        sa.CheckConstraint("battery_level BETWEEN 0 AND 100", name="ck_telemetry_battery"),
        sa.CheckConstraint("lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="ck_telemetry_coords"),
        sa.CheckConstraint("speed_kmh >= 0", name="ck_telemetry_speed"),
    )
    op.create_index(
        "ix_telemetry_scooter_recorded", "telemetry_events", ["scooter_id", sa.text("recorded_at DESC")]
    )


def downgrade() -> None:
    op.drop_index("ix_telemetry_scooter_recorded", table_name="telemetry_events")
    op.drop_table("telemetry_events")