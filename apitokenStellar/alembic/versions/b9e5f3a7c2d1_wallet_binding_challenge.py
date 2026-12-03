"""wallet binding challenge

Revision ID: b9e5f3a7c2d1
Revises: f7a2b8c1d9e3
Create Date: 2026-12-02 17:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "b9e5f3a7c2d1"
down_revision = "f7a2b8c1d9e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wallet_binding_challenge",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("wallet", sa.String(length=200), nullable=False),
        sa.Column("domain", sa.String(length=100), nullable=False),
        sa.Column("nonce", sa.String(length=64), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.Column("date_created", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "expires_at > issued_at", name="ck_wallet_binding_challenge_window"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("nonce", name="uq_wallet_binding_challenge_nonce"),
    )
    op.create_index(
        op.f("ix_wallet_binding_challenge_user_id"),
        "wallet_binding_challenge",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    # The user_id index backs a foreign key on MySQL, so it must not be dropped
    # on its own; DROP TABLE removes it on every dialect.
    op.drop_table("wallet_binding_challenge")
