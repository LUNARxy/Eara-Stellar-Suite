"""deploy idempotency key

The deployment claim is a conditional UPDATE, and the key stored here binds a
retry to the request that failed: same invest, same admins/threshold/name/symbol.
Without it, a second request could re-claim a failed deployment with different
constructor arguments and create an instance nobody approved.

Purely additive.

Revision ID: c71d0e5f8a20
Revises: 9a1c4e7d2b30
Create Date: 2026-12-02 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c71d0e5f8a20'
down_revision = 'a1b7c3e5f9d2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'invest',
        sa.Column('deploy_idempotency_key', sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('invest', 'deploy_idempotency_key')
