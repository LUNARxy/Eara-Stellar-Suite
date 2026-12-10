"""CSRF for cookie-authenticated mutations and the exact CORS allowlist.

Maps to OpenSpec `session-security` (task 8.4): SS-12 cross-site mutation,
SS-13 unknown origin, SS-14 preflight. Both controls are backend-only; the
frontends have to send `X-CSRF-Token` and stop relying on a wildcard origin
when their half of 8.4 lands.
"""

import uuid
from datetime import datetime

import pytest
from pydantic import ValidationError
from stellar_sdk import Keypair

import config
from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal
from api.v1.models import models_security, models_user
from api.v1.services import sessions
from config import Settings

PASSWORD = "S3cure-Passphrase-For-Tests"
LOGIN = "/v1/public/login/access_token"
REFRESH = "/v1/public/login/access_token_refresh"
LOGOUT = "/v1/public/login/logout"
ALLOWED_ORIGIN = "http://localhost:8081"
UNKNOWN_ORIGIN = "https://attacker.example"


@pytest.fixture
def investor(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"csrf-{suffix}@example.com",
        hashed_password=_get_password_hash(PASSWORD),
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        token_version=0,
        wallet_address=Keypair.random().public_key,
    )
    session.add(user)
    session.commit()
    payload = {"id": user.id, "email": user.email}
    session.close()
    yield payload

    session = SessionLocal()
    session.query(models_security.UserSession).filter(
        models_security.UserSession.user_id == payload["id"]
    ).delete(synchronize_session=False)
    session.query(models_user.User).filter(
        models_user.User.id == payload["id"]
    ).delete(synchronize_session=False)
    session.commit()
    session.close()


def _login(client, email):
    return client.post(LOGIN, data={"username": email, "password": PASSWORD})


def _cookie_value(response, name):
    for line in response.headers.get_list("set-cookie"):
        if line.startswith(f"{name}="):
            return line.split(";", 1)[0].split("=", 1)[1]
    return None


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------


def _present(client, refresh_token):
    client.cookies.clear()
    client.cookies.set(sessions.refresh_cookie_name(), refresh_token)


def test_cross_site_refresh_without_csrf_is_refused(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())

    _present(client, refresh_token)
    response = client.get(
        REFRESH, headers={"Origin": UNKNOWN_ORIGIN}
    )

    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]


def test_refresh_with_a_wrong_csrf_value_is_refused(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())

    _present(client, refresh_token)
    response = client.get(REFRESH, headers={"X-CSRF-Token": "not-the-token"})

    assert response.status_code == 403


def test_cross_site_logout_without_csrf_leaves_the_session_open(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())
    csrf = login.json()["csrf_token"]

    _present(client, refresh_token)
    refused = client.post(LOGOUT, headers={"Origin": UNKNOWN_ORIGIN})
    assert refused.status_code == 403

    # The session was not revoked by the cross-site attempt.
    rotated = client.get(REFRESH, headers={"X-CSRF-Token": csrf})
    assert rotated.status_code == 200, rotated.text


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------


def test_allowed_origin_gets_credentials_approval(client):
    response = client.get("/openapi.json", headers={"Origin": ALLOWED_ORIGIN})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"
    assert response.headers["access-control-allow-origin"] != "*"


def test_unknown_origin_gets_no_cors_approval(client):
    response = client.get("/openapi.json", headers={"Origin": UNKNOWN_ORIGIN})

    assert "access-control-allow-origin" not in response.headers


def test_preflight_lists_only_the_permitted_methods_and_headers(client):
    response = client.options(
        "/v1/private/invest/list",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization, x-csrf-token",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    allowed_methods = {
        method.strip()
        for method in response.headers["access-control-allow-methods"].split(",")
    }
    assert allowed_methods == {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
    assert "*" not in allowed_methods
    allowed_headers = {
        header.strip().lower()
        for header in response.headers["access-control-allow-headers"].split(",")
    }
    # Starlette always adds the CORS-safelisted request headers; nothing else.
    assert allowed_headers == {
        "accept",
        "accept-language",
        "content-language",
        "content-type",
        "authorization",
        "x-csrf-token",
        "x-request-id",
        "white-label-access-key",
    }
    assert "*" not in allowed_headers


def test_preflight_allows_the_white_label_header(client):
    response = client.options(
        "/v1/public/login/access_token",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "white-label-access-key",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    allowed_headers = {
        header.strip().lower()
        for header in response.headers["access-control-allow-headers"].split(",")
    }
    assert "white-label-access-key" in allowed_headers


def test_preflight_from_unknown_origin_is_refused(client):
    response = client.options(
        "/v1/private/invest/list",
        headers={
            "Origin": UNKNOWN_ORIGIN,
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_preflight_with_a_disallowed_method_is_refused(client):
    response = client.options(
        "/v1/private/invest/list",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "TRACE",
        },
    )

    assert response.status_code == 400


def test_preflight_with_a_disallowed_header_is_refused(client):
    response = client.options(
        "/v1/private/invest/list",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-not-allowed",
        },
    )

    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _settings(**overrides):
    values = {
        "SQLALCHEMY_DATABASE_URL": "sqlite://",
        "JWT_SECRET_KEY": "test-only-jwt-secret-not-for-production",
    }
    values.update(overrides)
    return Settings(**values)


def test_configuration_rejects_a_wildcard_origin():
    with pytest.raises(ValidationError):
        _settings(CORS_ALLOWED_ORIGINS=["*"])


def test_configuration_defaults_are_exact_per_environment():
    development = _settings(ENVIRONMENT="development", CORS_ALLOWED_ORIGINS="")
    assert development.CORS_ALLOWED_ORIGINS == config.DEVELOPMENT_CORS_ORIGINS
    assert "*" not in development.CORS_ALLOWED_ORIGINS

    # Outside development there is no implicit origin: deny by default.
    test_env = _settings(ENVIRONMENT="test", CORS_ALLOWED_ORIGINS="")
    assert test_env.CORS_ALLOWED_ORIGINS == []


def test_configuration_normalises_an_explicit_list():
    settings = _settings(
        ENVIRONMENT="test",
        CORS_ALLOWED_ORIGINS="https://admin.example.com/, https://app.example.com",
    )

    assert settings.CORS_ALLOWED_ORIGINS == [
        "https://admin.example.com",
        "https://app.example.com",
    ]
