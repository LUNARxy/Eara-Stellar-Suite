"""Session transport: cookie refresh, rotation, reuse and current-state auth.

Maps to OpenSpec `session-security` (tasks 8.1-8.3):

* SS-01/SS-02 the refresh token is not in the body and the cookie is HttpOnly
* SS-03/SS-04 refresh rotates, reuse revokes the family
* SS-05/SS-06 purpose is explicit (refresh-as-bearer and access-at-refresh fail)
* SS-07 logout revokes server-side
* SS-08..SS-11 current state decides: deactivated, version change, refresh
  re-reads KYC, sensitive actions re-check KYC and wallet
"""

import uuid
from datetime import datetime, timedelta

import pytest
from jose import jwt
from stellar_sdk import Keypair

import config
from api.v1 import deps, roles
from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal
from api.v1.models import models_security, models_user
from api.v1.services import sessions

PASSWORD = "S3cure-Passphrase-For-Tests"
LOGIN = "/v1/public/login/access_token"
REFRESH = "/v1/public/login/access_token_refresh"
LOGOUT = "/v1/public/login/logout"
PROTECTED = "/v1/private/invest/list"


def _user(**overrides):
    suffix = uuid.uuid4().hex
    values = dict(
        email=f"sess-{suffix}@example.com",
        hashed_password=_get_password_hash(PASSWORD),
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        token_version=0,
        wallet_address=Keypair.random().public_key,
    )
    values.update(overrides)
    session = SessionLocal()
    user = models_user.User(**values)
    session.add(user)
    session.commit()
    user_id = user.id
    session.close()
    return {
        "id": user_id,
        "email": values["email"],
        "wallet": values["wallet_address"],
    }


def _cleanup(*user_ids):
    session = SessionLocal()
    ids = list(user_ids)
    session.query(models_security.UserSession).filter(
        models_security.UserSession.user_id.in_(ids)
    ).delete(synchronize_session=False)
    session.query(models_security.WalletBinding).filter(
        models_security.WalletBinding.user_id.in_(ids)
    ).delete(synchronize_session=False)
    session.query(models_user.User).filter(
        models_user.User.id.in_(ids)
    ).delete(synchronize_session=False)
    session.commit()
    session.close()


@pytest.fixture
def investor(migrated_database):
    user = _user()
    yield user
    _cleanup(user["id"])


def _login(client, email, password=PASSWORD, scope=None):
    payload = {"username": email, "password": password}
    if scope:
        payload["scope"] = scope
    return client.post(LOGIN, data=payload)


def _set_cookie_headers(response):
    return response.headers.get_list("set-cookie")


def _cookie_line(response, name):
    for line in _set_cookie_headers(response):
        if line.startswith(f"{name}="):
            return line
    return ""


def _cookie_value(response, name):
    """Read a token from `Set-Cookie` instead of the shared client jar."""
    line = _cookie_line(response, name)
    if not line:
        return None
    return line.split(";", 1)[0].split("=", 1)[1]


def _refresh(client, *, csrf, refresh_token):
    """Refresh presenting exactly one cookie, like a browser that holds it."""
    client.cookies.clear()
    client.cookies.set(sessions.refresh_cookie_name(), refresh_token)
    headers = {"X-CSRF-Token": csrf} if csrf is not None else {}
    return client.get(REFRESH, headers=headers)


# ---------------------------------------------------------------------------
# 8.1 - cookie transport
# ---------------------------------------------------------------------------


def test_login_sets_httponly_refresh_cookie_and_keeps_it_out_of_the_body(
    client, investor
):
    client.cookies.clear()
    response = _login(client, investor["email"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert "refresh_access_token" not in body
    assert "refresh_token" not in body
    assert body["access_token"]
    assert body["token_type"] == "bearer"

    refresh_cookie = _cookie_line(response, sessions.refresh_cookie_name())
    assert refresh_cookie
    assert "HttpOnly" in refresh_cookie
    assert "samesite=lax" in refresh_cookie.lower()
    assert f"Path={config.settings.AUTH_COOKIE_PATH}" in refresh_cookie

    # The CSRF value is readable by design: JavaScript has to echo it.
    csrf_cookie = _cookie_line(response, sessions.csrf_cookie_name())
    assert csrf_cookie
    assert "HttpOnly" not in csrf_cookie
    assert body["csrf_token"] == _cookie_value(response, sessions.csrf_cookie_name())


def test_secure_flag_follows_configuration(client, investor, monkeypatch):
    client.cookies.clear()
    monkeypatch.setattr(config.settings, "AUTH_COOKIE_SECURE", True)

    response = _login(client, investor["email"])

    assert "Secure" in _cookie_line(response, sessions.refresh_cookie_name())
    assert "Secure" in _cookie_line(response, sessions.csrf_cookie_name())


def test_development_cookie_is_not_secure_over_http(client, investor):
    client.cookies.clear()

    response = _login(client, investor["email"])

    assert "Secure" not in _cookie_line(response, sessions.refresh_cookie_name())


def test_refresh_cookie_is_not_accepted_as_a_bearer_credential(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())

    response = client.get(
        PROTECTED, headers={"Authorization": f"Bearer {refresh_token}"}
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_legacy_refresh_jwt_is_not_a_bearer_credential(client, investor):
    client.cookies.clear()
    forged = jwt.encode(
        {
            "id": str(investor["id"]),
            "role": roles.ROLE_USER,
            "email": investor["email"],
            "token_use": "refresh",
            "exp": datetime.utcnow() + timedelta(minutes=10),
        },
        deps.SECRET_KEY,
        algorithm=deps.ALGORITHM,
    )

    response = client.get(PROTECTED, headers={"Authorization": f"Bearer {forged}"})

    assert response.status_code == 401


def test_access_token_is_not_accepted_by_the_refresh_endpoint(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    access_token = login.json()["access_token"]
    csrf = login.json()["csrf_token"]

    response = _refresh(client, csrf=csrf, refresh_token=access_token)

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# 8.2 - rotation, reuse detection and logout
# ---------------------------------------------------------------------------


def test_refresh_rotates_the_cookie_and_invalidates_the_previous_one(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    old_refresh = _cookie_value(login, sessions.refresh_cookie_name())
    old_csrf = login.json()["csrf_token"]

    rotated = _refresh(client, csrf=old_csrf, refresh_token=old_refresh)

    assert rotated.status_code == 200, rotated.text
    new_refresh = _cookie_value(rotated, sessions.refresh_cookie_name())
    new_csrf = rotated.json()["csrf_token"]
    assert new_refresh and new_refresh != old_refresh
    assert new_csrf != old_csrf
    assert rotated.json()["access_token"] != login.json()["access_token"]

    replay = _refresh(client, csrf=old_csrf, refresh_token=old_refresh)
    assert replay.status_code == 401


def test_reused_refresh_token_revokes_the_whole_family(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    first_refresh = _cookie_value(login, sessions.refresh_cookie_name())
    first_csrf = login.json()["csrf_token"]

    rotated = _refresh(client, csrf=first_csrf, refresh_token=first_refresh)
    second_refresh = _cookie_value(rotated, sessions.refresh_cookie_name())
    second_csrf = rotated.json()["csrf_token"]

    # Replaying the consumed token is reuse: the family is revoked.
    replay = _refresh(client, csrf=first_csrf, refresh_token=first_refresh)
    assert replay.status_code == 401

    # The newest token belonged to that family, so it stops working too.
    after = _refresh(client, csrf=second_csrf, refresh_token=second_refresh)
    assert after.status_code == 401

    session = SessionLocal()
    reasons = {
        row.revoked_reason
        for row in session.query(models_security.UserSession)
        .filter(models_security.UserSession.user_id == investor["id"])
        .all()
    }
    session.close()
    assert sessions.REUSE_DETECTED in reasons


def test_logout_revokes_the_session_server_side(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())
    csrf = login.json()["csrf_token"]

    logout = client.post(LOGOUT, headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}

    refused = _refresh(client, csrf=csrf, refresh_token=refresh_token)
    assert refused.status_code == 401


def test_expired_refresh_token_is_refused(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())
    csrf = login.json()["csrf_token"]

    session = SessionLocal()
    session.query(models_security.UserSession).filter(
        models_security.UserSession.user_id == investor["id"]
    ).update(
        {"expires_at": datetime.utcnow() - timedelta(seconds=1)},
        synchronize_session=False,
    )
    session.commit()
    session.close()

    response = _refresh(client, csrf=csrf, refresh_token=refresh_token)
    assert response.status_code == 401


def test_session_expiry_is_the_configured_refresh_lifetime(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])

    assert login.json()["expires_in"] == config.settings.AUTH_ACCESS_TOKEN_EXPIRE_MINUTES * 60
    assert login.json()["expiration"] > 0


# ---------------------------------------------------------------------------
# 8.3 - authorization reflects current account state
# ---------------------------------------------------------------------------


def test_deactivated_account_token_stops_working(client, investor):
    client.cookies.clear()
    access_token = _login(client, investor["email"]).json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    assert client.get(PROTECTED, headers=headers).status_code == 200

    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"is_active": False}, synchronize_session=False)
    session.commit()
    session.close()

    assert client.get(PROTECTED, headers=headers).status_code == 401


def test_token_version_change_invalidates_older_tokens(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    access_token = login.json()["access_token"]
    csrf = login.json()["csrf_token"]
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())

    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"token_version": 1}, synchronize_session=False)
    session.commit()
    session.close()

    stale = client.get(PROTECTED, headers={"Authorization": f"Bearer {access_token}"})
    assert stale.status_code == 401

    # The refresh still works and issues a token carrying the current version.
    rotated = _refresh(client, csrf=csrf, refresh_token=refresh_token)
    assert rotated.status_code == 200, rotated.text
    payload = jwt.decode(
        rotated.json()["access_token"], deps.SECRET_KEY, algorithms=[deps.ALGORITHM]
    )
    assert payload["token_version"] == 1
    fresh = rotated.json()["access_token"]
    assert (
        client.get(PROTECTED, headers={"Authorization": f"Bearer {fresh}"}).status_code
        == 200
    )


def test_refresh_reads_current_kyc_instead_of_the_old_claim(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    csrf = login.json()["csrf_token"]
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())
    old_payload = jwt.decode(
        login.json()["access_token"], deps.SECRET_KEY, algorithms=[deps.ALGORITHM]
    )
    assert old_payload["kyc_valid"] == 1

    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"kyc_valid": 0}, synchronize_session=False)
    session.commit()
    session.close()

    rotated = _refresh(client, csrf=csrf, refresh_token=refresh_token)
    assert rotated.status_code == 200, rotated.text
    payload = jwt.decode(
        rotated.json()["access_token"], deps.SECRET_KEY, algorithms=[deps.ALGORITHM]
    )
    assert payload["kyc_valid"] == 0


def test_kyc_change_bumps_the_token_version(client, investor, monkeypatch):
    from api.v1.emails import emails
    from api.v1.endpoints.private import users as users_endpoint

    async def _no_email(*args, **kwargs):
        return None

    monkeypatch.setattr(emails, "send_email_kyc_ko", _no_email)
    monkeypatch.setattr(
        users_endpoint, "approve_wallet_compliance", lambda *a, **k: None
    )

    session = SessionLocal()
    admin = models_user.UserAdmin(
        user=f"admin-{uuid.uuid4().hex}",
        hashed_password=_get_password_hash(PASSWORD),
        date_created=datetime.utcnow(),
    )
    session.add(admin)
    session.commit()
    admin_id = admin.id
    admin_name = admin.user
    session.close()

    client.cookies.clear()
    login = _login(client, investor["email"])
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())
    admin_login = _login(client, admin_name, scope="admin")
    client.cookies.clear()
    assert admin_login.status_code == 200, admin_login.text
    admin_token = admin_login.json()["access_token"]

    try:
        response = client.put(
            f"/v1/private/users/update_kyc_status/{investor['id']}",
            data={"type_validate": 3, "kyc_no_valid_reason": "documents"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200, response.text

        session = SessionLocal()
        version = (
            session.query(models_user.User.token_version)
            .filter(models_user.User.id == investor["id"])
            .scalar()
        )
        session.close()
        assert version == 1

        stale = client.get(
            PROTECTED, headers={"Authorization": f"Bearer {login.json()['access_token']}"}
        )
        assert stale.status_code == 401

        # KYC changes do not end the session: the refresh reflects the new state.
        rotated = _refresh(
            client,
            csrf=login.json()["csrf_token"],
            refresh_token=refresh_token,
        )
        assert rotated.status_code == 200, rotated.text
    finally:
        session = SessionLocal()
        session.query(models_user.UserAdmin).filter(
            models_user.UserAdmin.id == admin_id
        ).delete()
        session.commit()
        session.close()


def test_deactivated_account_cannot_refresh(client, investor):
    client.cookies.clear()
    login = _login(client, investor["email"])
    csrf = login.json()["csrf_token"]
    refresh_token = _cookie_value(login, sessions.refresh_cookie_name())

    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"is_active": False}, synchronize_session=False)
    session.commit()
    session.close()

    refused = _refresh(client, csrf=csrf, refresh_token=refresh_token)
    assert refused.status_code == 401


def test_sensitive_action_requires_valid_kyc(client, investor):
    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"kyc_valid": 0}, synchronize_session=False)
    session.commit()
    session.close()

    client.cookies.clear()
    access_token = _login(client, investor["email"]).json()["access_token"]

    response = client.post(
        "/v1/private/mint/quote",
        json={"order_id": str(uuid.uuid4())},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 403
    assert "KYC" in response.json()["detail"]


def test_sensitive_action_requires_a_bound_wallet(client, investor):
    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"wallet_address": None}, synchronize_session=False)
    session.commit()
    session.close()

    client.cookies.clear()
    access_token = _login(client, investor["email"]).json()["access_token"]

    response = client.post(
        "/v1/private/mint/quote",
        json={"order_id": str(uuid.uuid4())},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 409


def test_sensitive_action_rejects_a_stale_wallet_binding(client, investor):
    session = SessionLocal()
    session.add(
        models_security.WalletBinding(
            user_id=investor["id"],
            wallet_address=Keypair.random().public_key,
            network="testnet",
            bound_at=datetime.utcnow(),
        )
    )
    session.commit()
    session.close()

    client.cookies.clear()
    access_token = _login(client, investor["email"]).json()["access_token"]

    response = client.post(
        "/v1/private/mint/quote",
        json={"order_id": str(uuid.uuid4())},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 409


def test_kyc_claim_is_not_trusted_for_a_sensitive_action(client, investor):
    """The token says KYC is valid; the database says otherwise."""
    session = SessionLocal()
    session.query(models_user.User).filter(
        models_user.User.id == investor["id"]
    ).update({"kyc_valid": 0}, synchronize_session=False)
    session.commit()
    session.close()

    token = jwt.encode(
        {
            "id": str(investor["id"]),
            "role": roles.ROLE_USER,
            "email": investor["email"],
            "kyc_valid": 1,
            "token_use": "access",
            "token_version": 0,
            "exp": datetime.utcnow() + timedelta(minutes=10),
        },
        deps.SECRET_KEY,
        algorithm=deps.ALGORITHM,
    )

    response = client.post(
        "/v1/private/mint/quote",
        json={"order_id": str(uuid.uuid4())},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403


def test_unknown_role_claim_is_refused(client, investor):
    token = jwt.encode(
        {
            "id": str(investor["id"]),
            "role": "ROLE_SUPERADMIN",
            "email": investor["email"],
            "token_use": "access",
            "token_version": 0,
            "exp": datetime.utcnow() + timedelta(minutes=10),
        },
        deps.SECRET_KEY,
        algorithm=deps.ALGORITHM,
    )

    response = client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Revocation is scoped to the principal table
# ---------------------------------------------------------------------------


def _principal_sessions(principal_id):
    """An investor and an administrator session that share one id.

    `users` and `users_admins` have independent sequences, so id N of one table
    is also a valid id of the other and `user_id` alone cannot tell them apart.
    """
    session = SessionLocal()
    rows = {}
    for role in (roles.ROLE_USER, roles.ROLE_ADMIN):
        row = models_security.UserSession(
            id=str(uuid.uuid4()),
            user_id=principal_id,
            role=role,
            token_family=str(uuid.uuid4()),
            refresh_token_hash=uuid.uuid4().hex,
            csrf_token_hash="c" * 64,
            is_revoked=False,
            date_created=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(days=1),
        )
        session.add(row)
        rows[role] = row.id
    session.commit()
    session.close()
    return rows


def _cleanup_principal_sessions(principal_id):
    session = SessionLocal()
    session.query(models_security.UserSession).filter(
        models_security.UserSession.user_id == principal_id
    ).delete(synchronize_session=False)
    session.commit()
    session.close()


def _is_revoked(session_id):
    session = SessionLocal()
    try:
        return session.get(models_security.UserSession, session_id).is_revoked
    finally:
        session.close()


def test_revoking_an_investor_leaves_the_admin_with_the_same_id(migrated_database):
    principal_id = 700_000 + int(uuid.uuid4().int % 100_000)
    rows = _principal_sessions(principal_id)
    try:
        session = SessionLocal()
        revoked = sessions.revoke_user_sessions(
            session, principal_id, reason=sessions.PASSWORD_CHANGE
        )
        session.close()

        assert revoked == 1
        assert _is_revoked(rows[roles.ROLE_USER]) is True
        assert _is_revoked(rows[roles.ROLE_ADMIN]) is False
    finally:
        _cleanup_principal_sessions(principal_id)


def test_revoking_an_admin_leaves_the_investor_with_the_same_id(migrated_database):
    principal_id = 800_000 + int(uuid.uuid4().int % 100_000)
    rows = _principal_sessions(principal_id)
    try:
        session = SessionLocal()
        revoked = sessions.revoke_user_sessions(
            session,
            principal_id,
            reason=sessions.ACCOUNT_DISABLED,
            role=roles.ROLE_ADMIN,
        )
        session.close()

        assert revoked == 1
        assert _is_revoked(rows[roles.ROLE_ADMIN]) is True
        assert _is_revoked(rows[roles.ROLE_USER]) is False
    finally:
        _cleanup_principal_sessions(principal_id)

