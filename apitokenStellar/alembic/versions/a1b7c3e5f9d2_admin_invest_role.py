"""back-office roles and scoped-access audit events

Tasks 9.1-9.4 of `security-hardening`. Two additive changes:

* `users_admins.role` distinguishes a global `superadmin` from a
  `project_admin` whose authority is limited to the invests granted in
  `admin_invest_scope`. Existing rows are backfilled as `superadmin` through the
  server default, because the only administrator that exists today is the
  bootstrap account and it must keep working.
* `security_audit_event` accepts the new `invest_scope` event so a rejected
  cross-tenant attempt leaves a durable record instead of only a log line.

Revision ID: a1b7c3e5f9d2
Revises: e8b4a2c6d1f0
Create Date: 2026-12-02 19:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a1b7c3e5f9d2"
down_revision = "e8b4a2c6d1f0"
branch_labels = None
depends_on = None

_OLD_EVENTS = (
    "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
    "'registration', 'kyc_submission')"
)
_NEW_EVENTS = (
    "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
    "'registration', 'kyc_submission', 'invest_scope')"
)


def upgrade() -> None:
    with op.batch_alter_table("users_admins") as batch_op:
        batch_op.add_column(
            sa.Column(
                "role",
                sa.String(length=30),
                nullable=False,
                server_default="ROLE_SUPERADMIN",
                comment="ROLE_SUPERADMIN (global) or ROLE_PROJECT_ADMIN (scoped)",
            )
        )

    with op.batch_alter_table("security_audit_event") as batch_op:
        batch_op.drop_constraint("ck_security_audit_event_type", type_="check")
        batch_op.create_check_constraint("ck_security_audit_event_type", _NEW_EVENTS)


def downgrade() -> None:
    # Rows written with the new event value would violate the old CHECK, so they
    # are reclassified before the constraint is restored.
    op.execute(
        sa.text(
            "UPDATE security_audit_event SET event = 'login' "
            "WHERE event = 'invest_scope'"
        )
    )
    with op.batch_alter_table("security_audit_event") as batch_op:
        batch_op.drop_constraint("ck_security_audit_event_type", type_="check")
        batch_op.create_check_constraint("ck_security_audit_event_type", _OLD_EVENTS)

    with op.batch_alter_table("users_admins") as batch_op:
        batch_op.drop_column("role")
