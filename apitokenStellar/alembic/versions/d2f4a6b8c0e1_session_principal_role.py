"""session role

`user_session.user_id` can point at `users` or `users_admins`, and those ids
overlap. The refresh path needs to know which table to load the current account
state from, so the session records the principal type it was opened for.

Purely additive: existing rows default to the investor role, which is the only
role sessions could be created for before this revision.

Revision ID: d2f4a6b8c0e1
Revises: b9e5f3a7c2d1
Create Date: 2026-12-02 15:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "d2f4a6b8c0e1"
down_revision = "b9e5f3a7c2d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_session",
        sa.Column(
            "role",
            sa.String(length=20),
            nullable=False,
            server_default="ROLE_USER",
        ),
    )


def downgrade() -> None:
    op.drop_column("user_session", "role")
