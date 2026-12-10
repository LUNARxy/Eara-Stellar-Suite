"""Signed wallet binding tests (OpenSpec 6.4/6.5)."""

import base64
import calendar
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError
from stellar_sdk import Keypair

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_security, models_user
from api.v1.services import wallet_identity
from api.v1.services.wallet_identity import bind_wallet, canonical_message, create_challenge


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(user_id, email="bind@example.com"):
    token = _create_access_token(
        {
            "id": str(user_id),
            "role": roles.ROLE_USER,
            "email": email,
            "name": "Investor",
            "kyc_valid": 1,
            "language": "es",
        },
        timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    users = [
        models_user.User(
            email=f"bind-{suffix}-{i}@example.com",
            hashed_password="not-a-real-hash",
            is_active=True,
            is_promoter=False,
            kyc_valid=0,
            token_version=0,
        )
        for i in range(2)
    ]
    session.add_all(users)
    session.commit()
    ids = {"users": [u.id for u in users], "emails": [u.email for u in users]}
    session.close()
    yield ids

    cleanup = SessionLocal()
    for uid in ids["users"]:
        cleanup.query(models_security.WalletBindingChallenge).filter(
            models_security.WalletBindingChallenge.user_id == uid
        ).delete(synchronize_session=False)
        cleanup.query(models_security.WalletBindingHistory).filter(
            models_security.WalletBindingHistory.user_id == uid
        ).delete(synchronize_session=False)
        cleanup.query(models_security.WalletBinding).filter(
            models_security.WalletBinding.user_id == uid
        ).delete(synchronize_session=False)
        cleanup.query(models_security.UserSession).filter(
            models_security.UserSession.user_id == uid
        ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id.in_(ids["users"])
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def _sign(keypair, message: str) -> str:
    return keypair.sign(message.encode("utf-8")).hex()


SEP53_PREFIX = b"Stellar Signed Message:\n"


def _sign_sep53(keypair, message: str) -> str:
    """Sign like Freighter `signMessage`: SEP-53 digest, base64 output."""
    digest = hashlib.sha256(SEP53_PREFIX + message.encode("utf-8")).digest()
    return base64.b64encode(keypair.sign(digest)).decode("ascii")


def _bind(db, user, wallet_kp):
    challenge = create_challenge(db, user=user, wallet=wallet_kp.public_key)
    return bind_wallet(
        db,
        user=user,
        wallet=challenge["wallet"],
        nonce=challenge["nonce"],
        issued_at=challenge["issued_at"],
        expires_at=challenge["expires_at"],
        signature=_sign(wallet_kp, challenge["message"]),
    )


def test_valid_signature_binds_wallet(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    result = _bind(db, user, kp)

    assert result["wallet"] == kp.public_key
    binding = (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == user.id)
        .one()
    )
    assert binding.wallet_address == kp.public_key
    assert user.wallet_address == kp.public_key
    assert user.kyc_valid == 0
    assert user.token_version == 1
    db.close()


def test_signature_from_another_key_is_refused(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    claimed = Keypair.random()
    attacker = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=claimed.public_key)

    with pytest.raises(Exception) as exc:
        bind_wallet(
            db,
            user=user,
            wallet=claimed.public_key,
            nonce=challenge["nonce"],
            issued_at=challenge["issued_at"],
            expires_at=challenge["expires_at"],
            signature=_sign(attacker, challenge["message"]),
        )
    assert getattr(exc.value, "status_code", None) == 422
    assert (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == user.id)
        .count()
        == 0
    )
    db.close()


def test_sep53_base64_signature_binds_wallet(seeded):
    """Freighter signs sha256("Stellar Signed Message:\\n" + message) as base64."""
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=kp.public_key)

    result = bind_wallet(
        db,
        user=user,
        wallet=kp.public_key,
        nonce=challenge["nonce"],
        issued_at=challenge["issued_at"],
        expires_at=challenge["expires_at"],
        signature=_sign_sep53(kp, challenge["message"]),
    )

    assert result["wallet"] == kp.public_key
    assert user.wallet_address == kp.public_key
    binding = (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == user.id)
        .one()
    )
    assert binding.wallet_address == kp.public_key
    db.close()


@pytest.mark.parametrize(
    "signature",
    [
        # A 64-byte signature over the wrong bytes, valid hex and base64.
        "00" * 64,
        # Valid base64, 64 bytes, but not a signature over this message.
        base64.b64encode(bytes(range(64))).decode("ascii"),
        # Not base64 and not hex.
        "not-a-signature!!",
        # 128 characters that are neither base64-64-bytes nor hex.
        "zz" * 64,
        # Right alphabet, wrong length.
        "ab" * 10,
    ],
)
def test_invalid_signatures_are_422_not_401(seeded, signature):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=kp.public_key)

    with pytest.raises(Exception) as exc:
        bind_wallet(
            db,
            user=user,
            wallet=kp.public_key,
            nonce=challenge["nonce"],
            issued_at=challenge["issued_at"],
            expires_at=challenge["expires_at"],
            signature=signature,
        )
    assert getattr(exc.value, "status_code", None) == 422
    assert getattr(exc.value, "status_code", None) != 401
    assert getattr(exc.value, "detail", None) == "server.Invalid signature"
    db.close()


def test_tampered_signature_is_422_not_401(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=kp.public_key)
    tampered = bytearray(kp.sign(challenge["message"].encode("utf-8")))
    tampered[0] ^= 0xFF

    with pytest.raises(Exception) as exc:
        bind_wallet(
            db,
            user=user,
            wallet=kp.public_key,
            nonce=challenge["nonce"],
            issued_at=challenge["issued_at"],
            expires_at=challenge["expires_at"],
            signature=bytes(tampered).hex(),
        )
    assert getattr(exc.value, "status_code", None) == 422
    assert getattr(exc.value, "detail", None) == "server.Invalid signature"
    db.close()


def test_endpoint_returns_422_with_invalid_signature_code(seeded, client):
    """A bad signature is a request error, not an expired access token."""
    user_id = seeded["users"][0]
    claimed = Keypair.random()
    attacker = Keypair.random()
    headers = _auth(user_id, seeded["emails"][0])

    challenge = client.post(
        "/v1/private/wallet/binding/challenge",
        json={"wallet": claimed.public_key},
        headers=headers,
    )
    assert challenge.status_code == 200, challenge.text
    payload = challenge.json()

    response = client.post(
        "/v1/private/wallet/binding",
        json={
            "wallet": payload["wallet"],
            "nonce": payload["nonce"],
            "issued_at": payload["issued_at"],
            "expires_at": payload["expires_at"],
            "signature": _sign(attacker, payload["message"]),
        },
        headers=headers,
    )

    assert response.status_code == 422, response.text
    assert response.json()["error_code"] == "invalid_signature"


def test_challenge_from_another_user_is_refused(seeded):
    db = SessionLocal()
    owner = db.get(models_user.User, seeded["users"][1])
    other = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=owner, wallet=kp.public_key)

    with pytest.raises(Exception) as exc:
        bind_wallet(
            db,
            user=other,
            wallet=kp.public_key,
            nonce=challenge["nonce"],
            issued_at=challenge["issued_at"],
            expires_at=challenge["expires_at"],
            signature=_sign(kp, challenge["message"]),
        )
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_expired_challenge_is_refused(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=kp.public_key)

    row = (
        db.query(models_security.WalletBindingChallenge)
        .filter(models_security.WalletBindingChallenge.nonce == challenge["nonce"])
        .one()
    )
    past = _now() - timedelta(minutes=5)
    issued_ts = calendar.timegm(past.utctimetuple())
    expires_ts = calendar.timegm((past + timedelta(minutes=1)).utctimetuple())
    row.issued_at = past
    row.expires_at = past + timedelta(minutes=1)
    db.commit()

    message = canonical_message(
        wallet_identity.WALLET_BINDING_DOMAIN,
        user.id,
        kp.public_key,
        challenge["nonce"],
        issued_ts,
        expires_ts,
    ).decode()
    with pytest.raises(Exception) as exc:
        bind_wallet(
            db,
            user=user,
            wallet=kp.public_key,
            nonce=challenge["nonce"],
            issued_at=issued_ts,
            expires_at=expires_ts,
            signature=_sign(kp, message),
        )
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_challenge_is_single_use(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=kp.public_key)
    signature = _sign(kp, challenge["message"])
    params = dict(
        wallet=kp.public_key,
        nonce=challenge["nonce"],
        issued_at=challenge["issued_at"],
        expires_at=challenge["expires_at"],
        signature=signature,
    )
    bind_wallet(db, user=user, **params)
    with pytest.raises(Exception) as exc:
        bind_wallet(db, user=user, **params)
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_rebinding_is_audited_and_resets_kyc(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    old = Keypair.random()
    _bind(db, user, old)

    user.kyc_valid = 1
    session_row = models_security.UserSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        token_family=str(uuid.uuid4()),
        refresh_token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        csrf_token_hash=uuid.uuid4().hex,
        expires_at=_now() + timedelta(days=1),
    )
    db.add(session_row)
    db.commit()
    token_version = user.token_version

    new = Keypair.random()
    result = _bind(db, user, new)

    assert result["rebound"] is True
    assert user.wallet_address == new.public_key
    assert user.kyc_valid == 0
    assert user.token_version == token_version + 1
    assert (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == user.id)
        .count()
        == 1
    )
    history = (
        db.query(models_security.WalletBindingHistory)
        .filter(models_security.WalletBindingHistory.user_id == user.id)
        .one()
    )
    assert history.wallet_address == old.public_key
    assert history.reason == "wallet_rebind"
    db.refresh(session_row)
    assert session_row.is_revoked is True
    assert session_row.revoked_reason == "wallet_rebind"
    db.close()


def test_two_active_wallets_are_impossible(seeded):
    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    _bind(db, user, Keypair.random())

    db.add(
        models_security.WalletBinding(
            user_id=user.id,
            wallet_address=Keypair.random().public_key,
            network="testnet",
            bound_at=_now(),
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()


def test_wallet_bound_to_another_account_is_refused(seeded):
    db = SessionLocal()
    owner = db.get(models_user.User, seeded["users"][1])
    kp = Keypair.random()
    _bind(db, owner, kp)

    other = db.get(models_user.User, seeded["users"][0])
    with pytest.raises(Exception) as exc:
        create_challenge(db, user=other, wallet=kp.public_key)
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_endpoints_issue_and_accept_the_challenge(seeded, client):
    db = SessionLocal()
    user_id = seeded["users"][0]
    db.close()
    kp = Keypair.random()
    headers = _auth(user_id, seeded["emails"][0])

    challenge = client.post(
        "/v1/private/wallet/binding/challenge",
        json={"wallet": kp.public_key},
        headers=headers,
    )
    assert challenge.status_code == 200, challenge.text
    payload = challenge.json()
    assert payload["domain"] == wallet_identity.WALLET_BINDING_DOMAIN
    assert payload["user_id"] == user_id
    assert payload["wallet"] == kp.public_key
    assert len(payload["nonce"]) == 64

    response = client.post(
        "/v1/private/wallet/binding",
        json={
            "wallet": payload["wallet"],
            "nonce": payload["nonce"],
            "issued_at": payload["issued_at"],
            "expires_at": payload["expires_at"],
            "signature": _sign(kp, payload["message"]),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["wallet"] == kp.public_key


def test_direct_wallet_update_is_gone(seeded, client):
    response = client.put(
        f"/v1/private/users/wallet/{seeded['users'][0]}",
        data={"wallet": Keypair.random().public_key},
        headers=_auth(seeded["users"][0], seeded["emails"][0]),
    )
    assert response.status_code == 410


def _emulate_mysql_datetime_write(db, nonce: str) -> None:
    """Rewrite the challenge timestamps the way MySQL `DATETIME` stores them.

    `DATETIME` without fractional seconds rounds half away from zero on write,
    while the signed payload carries whole seconds. Rounding the row here
    reproduces that write/read cycle on SQLite, where microseconds survive.
    """
    row = (
        db.query(models_security.WalletBindingChallenge)
        .filter(models_security.WalletBindingChallenge.nonce == nonce)
        .one()
    )
    for field in ("issued_at", "expires_at", "date_created"):
        value = getattr(row, field)
        if value is None:
            continue
        rounded = value.replace(microsecond=0)
        if value.microsecond >= 500000:
            rounded += timedelta(seconds=1)
        setattr(row, field, rounded)
    db.commit()


@pytest.mark.parametrize("microsecond", [500000, 750000, 999999])
def test_sub_second_creation_does_not_break_the_binding(seeded, monkeypatch, microsecond):
    """A challenge issued in the second half of a second must still bind.

    With `_timestamp()` flooring and MySQL rounding, `issued_at`/`expires_at`
    came back one second higher than the signed payload and every attempt in
    that window answered 409 `challenge_does_not_match_this_binding`.
    """
    fixed = _now().replace(microsecond=microsecond)
    monkeypatch.setattr(wallet_identity, "_utcnow", lambda: fixed)

    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][0])
    kp = Keypair.random()
    challenge = create_challenge(db, user=user, wallet=kp.public_key)

    # The issued payload is the persisted second, not a rounded neighbour.
    assert challenge["issued_at"] == calendar.timegm(fixed.utctimetuple())
    assert challenge["expires_at"] == challenge["issued_at"] + (
        wallet_identity.CHALLENGE_TTL_SECONDS
    )

    # Round-trip through the storage precision MySQL applies.
    _emulate_mysql_datetime_write(db, challenge["nonce"])

    result = bind_wallet(
        db,
        user=user,
        wallet=challenge["wallet"],
        nonce=challenge["nonce"],
        issued_at=challenge["issued_at"],
        expires_at=challenge["expires_at"],
        signature=_sign(kp, challenge["message"]),
    )
    assert result["wallet"] == kp.public_key
    db.close()


def test_returned_timestamps_are_what_the_row_holds(seeded, monkeypatch):
    fixed = _now().replace(microsecond=987654)
    monkeypatch.setattr(wallet_identity, "_utcnow", lambda: fixed)

    db = SessionLocal()
    user = db.get(models_user.User, seeded["users"][1])
    challenge = create_challenge(db, user=user, wallet=Keypair.random().public_key)
    row = (
        db.query(models_security.WalletBindingChallenge)
        .filter(models_security.WalletBindingChallenge.nonce == challenge["nonce"])
        .one()
    )
    assert row.issued_at.microsecond == 0
    assert row.expires_at.microsecond == 0
    assert challenge["issued_at"] == calendar.timegm(row.issued_at.utctimetuple())
    assert challenge["expires_at"] == calendar.timegm(row.expires_at.utctimetuple())
    db.close()

