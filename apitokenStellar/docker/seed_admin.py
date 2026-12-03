"""Create a first back-office admin user.

The schema is created by the compose `api-migrate` job (`alembic upgrade
head`), which runs before this script. This script only inserts one row in
`users_admins`, because there is no registration flow for admins: without it
the admin frontend cannot log in. It holds DML rights only, so it never creates
or alters tables.

Idempotent: it does nothing if the user already exists.
"""

import os
import sys
from datetime import datetime

from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal
from api.v1.models import models_user


MIN_PASSWORD_LENGTH = 12
WEAK_PASSWORDS = {
    "admin",
    "administrator",
    "password",
    "changeme",
    "change-me",
    "admin123",
    "123456",
    "qwerty",
}


def main() -> int:
    username = str(os.getenv("ADMIN_USER", "")).strip()
    password = str(os.getenv("ADMIN_PASSWORD", ""))

    if not username or not password:
        print(
            "ADMIN_USER and ADMIN_PASSWORD are required for the one-time admin bootstrap",
            file=sys.stderr,
        )
        return 2
    if (
        len(password) < MIN_PASSWORD_LENGTH
        or password.lower() in WEAK_PASSWORDS
        or password.lower() == username.lower()
    ):
        print(
            "ADMIN_PASSWORD is too weak: use at least 12 characters and no default value",
            file=sys.stderr,
        )
        return 3

    db = SessionLocal()
    try:
        # One-time bootstrap: once any administrator exists, externally supplied
        # credentials cannot create another one.
        existing = db.query(models_user.UserAdmin).first()
        if existing:
            print("admin bootstrap already completed, nothing to do")
            return 0

        db.add(
            models_user.UserAdmin(
                user=username,
                hashed_password=_get_password_hash(password),
                date_created=datetime.utcnow(),
            )
        )
        db.commit()
        print(f"admin user '{username}' created")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
