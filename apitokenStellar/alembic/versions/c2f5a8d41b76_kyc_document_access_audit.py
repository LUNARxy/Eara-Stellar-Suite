"""KYC document access audit event and audit target columns

Task 11.5 of `security-hardening`. Every read of a KYC document through its
signed URL, and every retention deletion, is appended to
`security_audit_event`. Two additive changes are needed:

* the CHECK constraint has to accept the new `kyc_document_access` value. The
  previous revision added `invest_scope` in the database but the model text
  still listed only the pre-9.1 events, so this migration writes the full union
  and leaves both sides agreeing;
* `resource` and `resource_id` record *what* the event acted on. Without them
  the trail proves an administrator read *a* document, not which one.

Revision ID: c2f5a8d41b76
Revises: c71d0e5f8a20
Create Date: 2026-12-02 20:20:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "c2f5a8d41b76"
down_revision = "c71d0e5f8a20"
branch_labels = None
depends_on = None

# c71d0e5f8a20 (the head before this revision) already accepted `invest_scope`
# through a1b7c3e5f9d2.
_OLD_EVENTS = (
    "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
    "'registration', 'kyc_submission', 'invest_scope')"
)
_NEW_EVENTS = (
    "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
    "'registration', 'kyc_submission', 'invest_scope', 'kyc_document_access')"
)


def upgrade() -> None:
    with op.batch_alter_table("security_audit_event") as batch_op:
        batch_op.add_column(
            sa.Column(
                "resource",
                sa.String(length=50),
                nullable=True,
                comment="target entity type",
            )
        )
        batch_op.add_column(
            sa.Column(
                "resource_id",
                sa.Integer(),
                nullable=True,
                comment="target entity id",
            )
        )
        batch_op.drop_constraint("ck_security_audit_event_type", type_="check")
        batch_op.create_check_constraint("ck_security_audit_event_type", _NEW_EVENTS)


def downgrade() -> None:
    # Rows carrying the new value would violate the old constraint, so they are
    # reclassified before it is restored rather than blocking the downgrade.
    op.execute(
        sa.text(
            "UPDATE security_audit_event SET event = 'kyc_submission' "
            "WHERE event = 'kyc_document_access'"
        )
    )
    with op.batch_alter_table("security_audit_event") as batch_op:
        batch_op.drop_constraint("ck_security_audit_event_type", type_="check")
        batch_op.create_check_constraint("ck_security_audit_event_type", _OLD_EVENTS)
        batch_op.drop_column("resource_id")
        batch_op.drop_column("resource")
