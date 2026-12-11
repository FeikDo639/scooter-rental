"""wallets, append-only wallet_transactions ledger, and fines

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "wallets",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("balance", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0.00")),
        sa.Column("currency", sa.String(8), nullable=False, server_default=sa.text("'KZT'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", name="wallets_user_id_key"),
    )

    op.create_table(
        "fines",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("ride_id", UUID, sa.ForeignKey("rides.id"), nullable=False),
        sa.Column("zone_id", UUID, sa.ForeignKey("geo_zones.id", ondelete="SET NULL"), nullable=True),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("lng", sa.Float, nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("issued_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('CHARGED','CANCELLED')", name="ck_fines_status"),
        sa.CheckConstraint("amount > 0", name="ck_fines_amount"),
    )
    op.create_index(
        "uq_fines_ride_charged", "fines", ["ride_id"], unique=True, postgresql_where=sa.text("status = 'CHARGED'")
    )
    op.create_index("ix_fines_user_created", "fines", ["user_id", "created_at"])

    op.create_table(
        "wallet_transactions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("wallet_id", UUID, sa.ForeignKey("wallets.id"), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("balance_after", sa.Numeric(12, 2), nullable=False),
        sa.Column("ride_id", UUID, sa.ForeignKey("rides.id"), nullable=True),
        sa.Column("fine_id", UUID, sa.ForeignKey("fines.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("type IN ('TOPUP','RIDE_PAYMENT','FINE','FINE_REFUND')", name="ck_wallet_tx_type"),
        sa.CheckConstraint(
            "(type IN ('TOPUP','FINE_REFUND') AND amount > 0) OR (type IN ('RIDE_PAYMENT','FINE') AND amount < 0)",
            name="ck_wallet_tx_amount_sign",
        ),
    )
    op.create_index("ix_wallet_tx_wallet_created", "wallet_transactions", ["wallet_id", "created_at"])
    op.create_index(
        "uq_wallet_tx_ride_payment",
        "wallet_transactions",
        ["ride_id"],
        unique=True,
        postgresql_where=sa.text("type = 'RIDE_PAYMENT'"),
    )
    op.create_index(
        "uq_wallet_tx_fine_type",
        "wallet_transactions",
        ["fine_id", "type"],
        unique=True,
        postgresql_where=sa.text("fine_id IS NOT NULL"),
    )

    # The ledger is append-only: corrections are new rows (e.g. FINE_REFUND), never edits.
    op.execute(
        """
        CREATE FUNCTION wallet_transactions_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'wallet_transactions is append-only (% is not allowed)', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_wallet_transactions_append_only
        BEFORE UPDATE OR DELETE ON wallet_transactions
        FOR EACH ROW EXECUTE FUNCTION wallet_transactions_append_only();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_wallet_transactions_append_only ON wallet_transactions")
    op.execute("DROP FUNCTION IF EXISTS wallet_transactions_append_only()")
    op.drop_table("wallet_transactions")
    op.drop_index("ix_fines_user_created", table_name="fines")
    op.drop_index("uq_fines_ride_charged", table_name="fines")
    op.drop_table("fines")
    op.drop_table("wallets")
