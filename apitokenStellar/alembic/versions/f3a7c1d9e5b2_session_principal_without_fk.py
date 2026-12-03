"""session principal without the users foreign key

`user_session.user_id` is deliberately polymorphic: `d2f4a6b8c0e1` added `role`
so the refresh path knows whether the id belongs to `users` (investor) or
`users_admins` (back office). The original FK to `users.id` contradicts that
design: an administrator id has no row in `users`, so MySQL rejected every
admin session with a foreign-key error and `POST /v1/public/login/access_token`
with `scope=admin` answered 503.

No single foreign key can enforce a two-table principal, so the broken one is
removed instead of replaced. `user_id` and `role` keep their meaning; integrity
for the admin side is the application's responsibility, exactly as it already
is for every other consumer of `users_admins`.

Revision ID: f3a7c1d9e5b2
Revises: c2f5a8d41b76
Create Date: 2026-12-03 12:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f3a7c1d9e5b2"
down_revision = "c2f5a8d41b76"
branch_labels = None
depends_on = None

_FK_NAME = "fk_user_session_user_id_users"
# SQLite stores the original foreign key inline and unnamed, so reflection
# cannot report the constraint name. Supplying a naming convention makes batch
# mode derive `_FK_NAME` from the reflected columns, which is the name it can
# then drop. MySQL keeps the auto-generated `user_session_ibfk_1`, so there the
# reflected name is used as-is.
_NAMING_CONVENTION = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}


def _user_id_foreign_key(bind):
    for foreign_key in sa.inspect(bind).get_foreign_keys("user_session"):
        if "user_id" in foreign_key["constrained_columns"]:
            return foreign_key
    return None


def upgrade() -> None:
    bind = op.get_bind()
    foreign_key = _user_id_foreign_key(bind)
    if foreign_key is None:
        return

    if bind.dialect.name == "sqlite":
        with op.batch_alter_table(
            "user_session", naming_convention=_NAMING_CONVENTION
        ) as batch_op:
            batch_op.drop_constraint(_FK_NAME, type_="foreignkey")
    else:
        op.drop_constraint(foreign_key["name"], "user_session", type_="foreignkey")


def downgrade() -> None:
    bind = op.get_bind()
    if _user_id_foreign_key(bind) is not None:
        return

    # Restores the pre-fix schema, which cannot represent admin sessions: on
    # MySQL this fails if any `ROLE_ADMIN` session exists, because its
    # `user_id` has no `users` row. That is expected; rolling back the schema
    # also rolls back the ability to open those sessions.
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("user_session") as batch_op:
            batch_op.create_foreign_key(_FK_NAME, "users", ["user_id"], ["id"])
    else:
        op.create_foreign_key(_FK_NAME, "user_session", "users", ["user_id"], ["id"])
