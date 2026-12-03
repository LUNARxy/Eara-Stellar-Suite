"""password reset tokens and security audit events

Task 8.5 of `security-hardening`: password reset stops generating a temporary
password and becomes a single-use, expiring token whose hash is stored here,
and every authentication attempt leaves an audit row.

Purely additive. `users.change_hashed_password` is left in place (the column is
still read by the legacy password-change path) but nothing writes a temporary
password into it any more; the login route no longer honours it.

Revision ID: e8b4a2c6d1f0
Revises: d2f4a6b8c0e1
Create Date: 2026-12-02 17:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e8b4a2c6d1f0"
down_revision = "d2f4a6b8c0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "password_reset_token",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.Column("requested_ip", sa.String(length=45), nullable=True),
        sa.Column("date_created", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "expires_at > date_created", name="ck_password_reset_token_window"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_password_reset_token_hash"),
    )
    op.create_index(
        op.f("ix_password_reset_token_user_id"),
        "password_reset_token",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "security_audit_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event", sa.String(length=50), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column(
            "account_hash",
            sa.String(length=64),
            nullable=True,
            comment="sha256 of the normalised identifier",
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=True,
            comment="users.id or users_admins.id",
        ),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "detail",
            sa.String(length=120),
            nullable=True,
            comment="reason code, never payload",
        ),
        sa.Column("date_created", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
            "'registration', 'kyc_submission')",
            name="ck_security_audit_event_type",
        ),
        sa.CheckConstraint(
            "outcome IN ('success', 'failure', 'denied')",
            name="ck_security_audit_event_outcome",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_security_audit_event_type_created",
        "security_audit_event",
        ["event", "date_created"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_security_audit_event_type_created", table_name="security_audit_event"
    )
    op.drop_table("security_audit_event")
    # ix_password_reset_token_user_id backs the user_id foreign key, so MySQL
    # refuses to drop it in isolation (error 1553); DROP TABLE handles both.
    op.drop_table("password_reset_token")
