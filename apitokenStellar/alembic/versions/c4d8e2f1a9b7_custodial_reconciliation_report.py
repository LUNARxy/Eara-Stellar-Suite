"""custodial reconciliation report

Adds one append-only row per reconciliation run so the latest verdict can gate
new custodial positions and the history stays auditable. Purely additive.

Revision ID: c4d8e2f1a9b7
Revises: 9a1c4e7d2b30
Create Date: 2026-12-02 14:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4d8e2f1a9b7'
down_revision = '9a1c4e7d2b30'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'reconciliation_report',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('invest_id', sa.Integer(), nullable=False),
        sa.Column('network', sa.String(length=20), nullable=False),
        sa.Column('contract_address', sa.String(length=200), nullable=True),
        sa.Column('treasury_address', sa.String(length=200), nullable=True),
        sa.Column('available_total', sa.BigInteger(), nullable=False),
        sa.Column('treasury_balance', sa.BigInteger(), nullable=True),
        sa.Column('orphaned_positions', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('details', sa.Text(), nullable=True),
        sa.Column('checked_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('ok', 'over_allocated', 'inconsistent', 'unavailable')",
            name='ck_reconciliation_report_status',
        ),
        sa.CheckConstraint(
            'available_total >= 0',
            name='ck_reconciliation_report_available_non_negative',
        ),
        sa.CheckConstraint(
            'treasury_balance IS NULL OR treasury_balance >= 0',
            name='ck_reconciliation_report_balance_non_negative',
        ),
        sa.CheckConstraint(
            'orphaned_positions >= 0',
            name='ck_reconciliation_report_orphans_non_negative',
        ),
        sa.ForeignKeyConstraint(['invest_id'], ['invest.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_reconciliation_report_invest_id'),
        'reconciliation_report',
        ['invest_id'],
        unique=False,
    )
    op.create_index(
        'ix_reconciliation_report_invest_checked',
        'reconciliation_report',
        ['invest_id', 'checked_at'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        'ix_reconciliation_report_invest_checked', table_name='reconciliation_report'
    )
    # ix_reconciliation_report_invest_id backs a foreign key: leave it to
    # DROP TABLE, or MySQL rejects the DROP INDEX (error 1553).
    op.drop_table('reconciliation_report')
