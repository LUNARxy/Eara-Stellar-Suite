"""document storage metadata

Adds the storage marker and content digest for the two document stores that were
plaintext before this change: fiat payment proofs (`invest_order`) and
supporting documents (`users_documents_others`). Purely additive; legacy rows
keep NULL and are treated as plaintext until the migration CLI rewrites them.

Revision ID: a4d9c2e7b1f3
Revises: f3a7c1d9e5b2
Create Date: 2026-12-03 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a4d9c2e7b1f3"
down_revision = "f3a7c1d9e5b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users_documents_others",
        sa.Column(
            "storage_kind",
            sa.String(length=16),
            nullable=True,
            comment="encrypted | legacy_file | legacy_base64",
        ),
    )
    op.add_column(
        "users_documents_others",
        sa.Column(
            "content_sha256",
            sa.String(length=64),
            nullable=True,
            comment="sha256 of the plaintext before encryption",
        ),
    )
    op.add_column(
        "invest_order",
        sa.Column(
            "proof_storage_kind",
            sa.String(length=16),
            nullable=True,
            comment="encrypted | legacy_file",
        ),
    )
    op.add_column(
        "invest_order",
        sa.Column(
            "proof_sha256",
            sa.String(length=64),
            nullable=True,
            comment="sha256 of the plaintext payment proof",
        ),
    )

    # The audit event allowlist is a CHECK constraint, so the two new event
    # names need it widened. Batch mode keeps this working on SQLite (the test
    # database) as well as MySQL.
    with op.batch_alter_table("security_audit_event") as batch_op:
        batch_op.drop_constraint("ck_security_audit_event_type", type_="check")
        batch_op.create_check_constraint(
            "ck_security_audit_event_type",
            "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
            "'registration', 'kyc_submission', 'invest_scope', 'kyc_document_access', "
            "'payment_proof_access', 'user_document_access')",
        )


def downgrade() -> None:
    # Rows carrying the new event values would violate the old constraint, so
    # they are reclassified before it is restored rather than blocking the
    # downgrade.
    op.execute(
        sa.text(
            "UPDATE security_audit_event SET event = 'kyc_submission' "
            "WHERE event IN ('payment_proof_access', 'user_document_access')"
        )
    )
    with op.batch_alter_table("security_audit_event") as batch_op:
        batch_op.drop_constraint("ck_security_audit_event_type", type_="check")
        batch_op.create_check_constraint(
            "ck_security_audit_event_type",
            "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
            "'registration', 'kyc_submission', 'invest_scope', 'kyc_document_access')",
        )

    op.drop_column("invest_order", "proof_sha256")
    op.drop_column("invest_order", "proof_storage_kind")
    op.drop_column("users_documents_others", "content_sha256")
    op.drop_column("users_documents_others", "storage_kind")
