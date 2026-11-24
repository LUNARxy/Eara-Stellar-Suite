"""Create the schema and a first back-office admin user.

`main.py` runs `Base.metadata.create_all()` for every model module at import
time, so the tables exist as soon as the API boots. This script does the same
thing explicitly and then inserts one row in `users_admins`, because there is
no registration flow for admins: without it the admin frontend cannot log in.

Idempotent: it does nothing if the user already exists.
"""

import os
import sys
from datetime import datetime

from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal, engine
from api.v1.models import models_blockchain, models_governor, models_invest, models_user


def main() -> int:
    for module in (models_invest, models_blockchain, models_user, models_governor):
        module.Base.metadata.create_all(bind=engine)

    username = os.getenv("ADMIN_USER", "admin")
    password = os.getenv("ADMIN_PASSWORD", "admin")

    db = SessionLocal()
    try:
        existing = (
            db.query(models_user.UserAdmin)
            .filter(models_user.UserAdmin.user == username)
            .first()
        )
        if existing:
            print(f"admin user '{username}' already exists, nothing to do")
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
