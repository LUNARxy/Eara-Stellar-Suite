"""quota reservations and staged profit distributions

Adds the materialized per-phase quota used by order creation and the item table
that makes distributions retryable without recalculation.

Revision ID: f7a2b8c1d9e3
Revises: e6b3c9d2a4f8
Create Date: 2026-12-02 16:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "f7a2b8c1d9e3"
down_revision = "e6b3c9d2a4f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("profit_distribution") as batch:
        batch.add_column(sa.Column("profit_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_profit_distribution_profit",
            "invest_profit",
            ["profit_id"],
            ["id"],
        )

    op.create_table(
        "profit_distribution_item",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("distribution_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("profit_amount", sa.BigInteger(), nullable=False),
        sa.Column("reinvest_amount", sa.BigInteger(), nullable=False),
        sa.Column("refund_amount", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("date_created", sa.DateTime(), nullable=False),
        sa.Column("date_modified", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'paid', 'failed')",
            name="ck_profit_distribution_item_status",
        ),
        sa.CheckConstraint(
            "profit_amount >= 0",
            name="ck_profit_distribution_item_profit_non_negative",
        ),
        sa.CheckConstraint(
            "reinvest_amount >= 0",
            name="ck_profit_distribution_item_reinvest_non_negative",
        ),
        sa.CheckConstraint(
            "refund_amount >= 0",
            name="ck_profit_distribution_item_refund_non_negative",
        ),
        sa.CheckConstraint(
            "profit_amount + reinvest_amount + refund_amount > 0",
            name="ck_profit_distribution_item_has_amount",
        ),
        sa.ForeignKeyConstraint(["distribution_id"], ["profit_distribution.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "distribution_id", "user_id", name="uq_profit_distribution_item_user"
        ),
    )
    op.create_index(
        op.f("ix_profit_distribution_item_distribution_id"),
        "profit_distribution_item",
        ["distribution_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_profit_distribution_item_user_id"),
        "profit_distribution_item",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "invest_phase_quota",
        sa.Column("invest_id", sa.Integer(), nullable=False),
        sa.Column("phase", sa.String(length=50), nullable=False),
        sa.Column("available", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "available >= 0", name="ck_invest_phase_quota_non_negative"
        ),
        sa.ForeignKeyConstraint(["invest_id"], ["invest.id"]),
        sa.PrimaryKeyConstraint("invest_id", "phase"),
    )
    op.execute(
        """
        INSERT INTO invest_phase_quota (invest_id, phase, available)
        SELECT p.invest_id,
               p.phase,
               p.max_tokens
               - COALESCE((
                   SELECT SUM(ui.num_tokens) FROM users_invest ui
                   WHERE ui.invest_id = p.invest_id
                     AND ui.phase = p.phase
                     AND ui.type = 2
                     AND ui.other_user_id IS NULL
                 ), 0)
               - COALESCE((
                   SELECT SUM(o.amount) FROM invest_order o
                   WHERE o.invest_id = p.invest_id
                     AND o.phase = p.phase
                     AND o.status IN ('created', 'pending_payment', 'submitted', 'approved')
                 ), 0)
        FROM invest_mint_phases p
        """
    )


def downgrade() -> None:
    # Dropping the table removes its indexes and FK constraints together; MySQL
    # cannot drop an index that still backs a foreign key (error 1553).
    op.drop_table("invest_phase_quota")
    op.drop_table("profit_distribution_item")
    with op.batch_alter_table("profit_distribution") as batch:
        batch.drop_constraint("fk_profit_distribution_profit", type_="foreignkey")
        batch.drop_column("profit_id")
