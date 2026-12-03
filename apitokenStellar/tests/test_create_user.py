"""`POST /v1/public/login/create_user` returns a usable, stable contract.

The endpoint used to return the ORM row, which FastAPI serialized as an empty
object (and, in the best case, would have leaked `hashed_password`). A client
needs the id of the account it just created and its state, and it must never
receive the password hash.
"""

import uuid

from api.v1.database import SessionLocal
from api.v1.models import models_user

EMAIL_KEYS = {"id", "email", "is_active", "kyc_valid", "language"}


def _email() -> str:
    return f"register-{uuid.uuid4().hex}@example.test"


def _cleanup(email: str) -> None:
    db = SessionLocal()
    db.query(models_user.User).filter(models_user.User.email == email).delete(
        synchronize_session=False
    )
    db.commit()
    db.close()


def test_create_user_returns_id_and_state(client):
    email = _email()
    try:
        response = client.post(
            "/v1/public/login/create_user",
            data={"email": email, "password": "a-strong-password", "language": "es"},
        )
        assert response.status_code == 200, response.text

        payload = response.json()
        assert set(payload) == EMAIL_KEYS
        assert isinstance(payload["id"], int) and payload["id"] > 0
        assert payload["email"] == email
        assert payload["is_active"] is True
        assert payload["kyc_valid"] == 0
        assert payload["language"] == "es"
        assert "hashed_password" not in payload
    finally:
        _cleanup(email)


def test_create_user_persists_the_row_it_reports(client):
    email = _email()
    try:
        response = client.post(
            "/v1/public/login/create_user",
            data={"email": email, "password": "a-strong-password"},
        )
        assert response.status_code == 200, response.text
        created = response.json()

        db = SessionLocal()
        row = db.query(models_user.User).filter(models_user.User.email == email).one()
        assert row.id == created["id"]
        assert bool(row.is_active) is created["is_active"]
        assert int(row.kyc_valid or 0) == created["kyc_valid"]
        assert row.language == created["language"]
        # The stored credential is a hash, never the submitted password.
        assert row.hashed_password != "a-strong-password"
        db.close()
    finally:
        _cleanup(email)


def test_create_user_duplicate_is_still_a_conflict(client):
    email = _email()
    try:
        first = client.post(
            "/v1/public/login/create_user",
            data={"email": email, "password": "a-strong-password"},
        )
        assert first.status_code == 200, first.text

        duplicate = client.post(
            "/v1/public/login/create_user",
            data={"email": email, "password": "a-strong-password"},
        )
        assert duplicate.status_code == 409, duplicate.text
    finally:
        _cleanup(email)
