"""custodial delivery evidence

Adds one append-only row per treasury `transfer` that fulfils a custodial
position. `UNIQUE(network, tx_hash)` makes one on-chain transaction count as at
most one delivery, and `admin_id`, amounts, treasury and wallet make the movement
auditable. Purely additive.

Revision ID: b3e6d1f9c8a4
Revises: a4d9c2e7b1f3
Create Date: 2026-12-03 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "b3e6d1f9c8a4"
down_revision = "a4d9c2e7b1f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "custodial_delivery",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("position_id", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.String(length=36), nullable=False),
        sa.Column("invest_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("admin_id", sa.Integer(), nullable=True),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("treasury_address", sa.String(length=200), nullable=False),
        sa.Column("wallet_address", sa.String(length=200), nullable=False),
        sa.Column("network", sa.String(length=20), nullable=False),
        sa.Column("tx_hash", sa.String(length=80), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("date_created", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "amount > 0", name="ck_custodial_delivery_amount_positive"
        ),
        sa.CheckConstraint(
            "network IN ('testnet', 'mainnet', 'futurenet')",
            name="ck_custodial_delivery_network",
        ),
        sa.ForeignKeyConstraint(["position_id"], ["custodial_position.id"]),
        sa.ForeignKeyConstraint(["order_id"], ["invest_order.id"]),
        sa.ForeignKeyConstraint(["invest_id"], ["invest.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["admin_id"], ["users_admins.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "network", "tx_hash", name="uq_custodial_delivery_network_tx_hash"
        ),
    )
    op.create_index(
        op.f("ix_custodial_delivery_position_id"),
        "custodial_delivery",
        ["position_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custodial_delivery_order_id"),
        "custodial_delivery",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custodial_delivery_invest_id"),
        "custodial_delivery",
        ["invest_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custodial_delivery_user_id"),
        "custodial_delivery",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custodial_delivery_admin_id"),
        "custodial_delivery",
        ["admin_id"],
        unique=False,
    )


def downgrade() -> None:
    # The indexes back foreign keys; DROP TABLE removes them, and MySQL rejects
    # an explicit DROP INDEX for a constraint-backed index.
    op.drop_table("custodial_delivery")
