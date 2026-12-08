"""geo zones table

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "geo_zones",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("polygon", postgresql.JSONB, nullable=False),
        sa.Column("speed_limit_kmh", sa.Integer, nullable=True),
        sa.Column("min_lat", sa.Float, nullable=False),
        sa.Column("max_lat", sa.Float, nullable=False),
        sa.Column("min_lng", sa.Float, nullable=False),
        sa.Column("max_lng", sa.Float, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name", name="geo_zones_name_key"),
        sa.CheckConstraint("type IN ('PARKING','NO_PARKING','SLOW','FORBIDDEN')", name="ck_geo_zones_type"),
        sa.CheckConstraint("speed_limit_kmh IS NULL OR speed_limit_kmh > 0", name="ck_geo_zones_speed"),
        sa.CheckConstraint(
            "min_lat BETWEEN -90 AND 90 AND max_lat BETWEEN -90 AND 90 AND min_lat <= max_lat",
            name="ck_geo_zones_lat_bbox",
        ),
        sa.CheckConstraint(
            "min_lng BETWEEN -180 AND 180 AND max_lng BETWEEN -180 AND 180 AND min_lng <= max_lng",
            name="ck_geo_zones_lng_bbox",
        ),
    )
    op.create_index(
        "ix_geo_zones_active_bbox", "geo_zones", ["is_active", "min_lat", "max_lat", "min_lng", "max_lng"]
    )
    op.create_index("ix_geo_zones_type_active", "geo_zones", ["type", "is_active"])


def downgrade() -> None:
    op.drop_index("ix_geo_zones_type_active", table_name="geo_zones")
    op.drop_index("ix_geo_zones_active_bbox", table_name="geo_zones")
    op.drop_table("geo_zones")