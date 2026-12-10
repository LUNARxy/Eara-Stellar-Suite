"""Signed-mint tests: v2 preimage parity, nonce failure and the compliance gate.

Maps to `signed-mint-quote` SMQ-07..SMQ-11, SMQ-19..SMQ-22 and to tasks 3.4,
3.6 (backend half) and 3.7. The golden preimage vector pins the byte layout
shared with `lunarxy-token`'s `test_helpers.rs`; the endpoint tests assert that
a failed nonce, a failed compliance lookup or a substituted order address
produces an HTTP error and *no* signature.
"""

import calendar
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from stellar_sdk import Keypair, StrKey, scval
from stellar_sdk.exceptions import BadSignatureError, NotFoundError

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import compliance, quotes, signed_mint
from api.v1.services.signed_mint import read_nonce_with_retries
from blockchain import nft_utils
from blockchain.stellar import stellar_utils
from blockchain.stellar.mint_preimage import (
    FUNCTION_USER_MINT,
    FUNCTION_USER_MINT_WITH_TOKEN,
    MINT_PREIMAGE_PREFIX_V2,
    MINT_PREIMAGE_V2_CUSTODIAL_LEN,
    MINT_PREIMAGE_V2_PAYMENT_LEN,
    PreimageError,
    build_mint_preimage_v2,
    mint_preimage_v2_hash,
    network_id_from_passphrase,
    raw_account_id,
    raw_contract_id,
)
from blockchain.stellar.stellar_utils import (
    NonceUnavailableError,
    get_user_nonce_strict,
)

TESTNET_PASSPHRASE = "Test SDF Network ; September 2015"
CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
CALLER = "GAZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTHCM6"
TREASURY = Keypair.random().public_key
QUOTE_ID = "00112233445566778899aabbccddeeff"

TESTNET_NETWORK_ID = bytes.fromhex(
    "cee0302d59844d32bdca915c8203dd44b33fbb7edc19051ea37abedf28ecd472"
)

# Produced independently with struct.pack + hashlib from the documented layout,
# so this is a known-answer test, not a restatement of the implementation.
GOLDEN_PREIMAGE_HEX = (
    "454152415f4d494e545f5632cee0302d59844d32bdca915c8203dd44b33fbb7e"
    "dc19051ea37abedf28ecd472b9c17a659ef022e894377993a0262b8d959f6e77"
    "2e42366e9190923ffe543c1c3333333333333333333333333333333333333333"
    "33333333333333333333333302e803000000000000000000000000000090d003"
    "0000000000000000000000000000112233445566778899aabbccddeeff070000"
    "00000000008095136d0000000044444444444444444444444444444444444444"
    "4444444444444444444444444455555555555555555555555555555555555555"
    "55555555555555555555555555"
)
GOLDEN_DIGEST_HEX = "cdfeb5e387b5fd9b2c247e3884fffccf7476eb00bb2dc12e9404ff01bc9eb08c"


def _golden_kwargs():
    return dict(
        network_id=TESTNET_NETWORK_ID,
        contract_id=raw_contract_id(CONTRACT),
        caller=raw_account_id(CALLER),
        function=FUNCTION_USER_MINT_WITH_TOKEN,
        amount=1000,
        total_payment=250000,
        quote_id=QUOTE_ID,
        nonce=7,
        expires_at=1830000000,
        payment_token=bytes([0x44]) * 32,
        treasury=bytes([0x55]) * 32,
    )


# ---------------------------------------------------------------------------
# Preimage parity
# ---------------------------------------------------------------------------


def test_preimage_matches_the_contract_golden_vector():
    preimage = build_mint_preimage_v2(**_golden_kwargs())

    assert len(preimage) == MINT_PREIMAGE_V2_PAYMENT_LEN == 237
    assert preimage.hex() == GOLDEN_PREIMAGE_HEX
    assert hashlib.sha256(preimage).hexdigest() == GOLDEN_DIGEST_HEX
    assert mint_preimage_v2_hash(**_golden_kwargs()).hex() == GOLDEN_DIGEST_HEX


def test_preimage_field_offsets_match_the_contract_helper():
    preimage = build_mint_preimage_v2(**_golden_kwargs())

    assert preimage[:12] == MINT_PREIMAGE_PREFIX_V2
    assert preimage[12:44] == TESTNET_NETWORK_ID
    assert preimage[44:76] == raw_contract_id(CONTRACT)
    assert preimage[76:108] == raw_account_id(CALLER)
    assert preimage[108] == FUNCTION_USER_MINT_WITH_TOKEN
    assert preimage[109:125] == (1000).to_bytes(16, "little", signed=True)
    assert preimage[125:141] == (250000).to_bytes(16, "little", signed=True)
    assert preimage[141:157] == bytes.fromhex(QUOTE_ID)
    assert preimage[157:165] == (7).to_bytes(8, "little")
    assert preimage[165:173] == (1830000000).to_bytes(8, "little")
    # Payment suffix: only for user_mint_with_token.
    assert preimage[173:205] == bytes([0x44]) * 32
    assert preimage[205:237] == bytes([0x55]) * 32


def test_custodial_preimage_is_173_bytes_and_has_no_payment_suffix():
    kwargs = _golden_kwargs()
    kwargs["function"] = FUNCTION_USER_MINT
    kwargs.pop("payment_token")
    kwargs.pop("treasury")

    preimage = build_mint_preimage_v2(**kwargs)

    assert len(preimage) == MINT_PREIMAGE_V2_CUSTODIAL_LEN == 173
    # Same prefix and trailer; only the function tag differs.
    assert preimage[:108] == build_mint_preimage_v2(**_golden_kwargs())[:108]
    assert preimage[109:] == build_mint_preimage_v2(**_golden_kwargs())[109:173]


def test_payment_fields_are_required_exactly_for_user_mint_with_token():
    no_payment = _golden_kwargs()
    no_payment.pop("payment_token")
    with pytest.raises(PreimageError):
        build_mint_preimage_v2(**no_payment)

    no_treasury = _golden_kwargs()
    no_treasury.pop("treasury")
    with pytest.raises(PreimageError):
        build_mint_preimage_v2(**no_treasury)

    custodial_with_payment = _golden_kwargs()
    custodial_with_payment["function"] = FUNCTION_USER_MINT
    with pytest.raises(PreimageError):
        build_mint_preimage_v2(**custodial_with_payment)


def test_every_field_changes_the_digest():
    base = mint_preimage_v2_hash(**_golden_kwargs())

    mutations = [
        {"network_id": bytes(32)},
        {"contract_id": bytes([0x92]) * 32},
        {"caller": bytes([0x93]) * 32},
        {"function": FUNCTION_USER_MINT, "payment_token": None, "treasury": None},
        {"amount": 1001},
        {"total_payment": 250001},
        {"quote_id": "ff" * 16},
        {"nonce": 8},
        {"expires_at": 1830000001},
        {"payment_token": bytes([0x46]) * 32},
        {"treasury": bytes([0x57]) * 32},
    ]
    for mutation in mutations:
        kwargs = _golden_kwargs()
        kwargs.update(mutation)
        if kwargs.get("function") == FUNCTION_USER_MINT:
            kwargs.pop("payment_token", None)
            kwargs.pop("treasury", None)
        assert mint_preimage_v2_hash(**kwargs) != base, mutation


def test_tag2_signature_does_not_verify_over_a_173_byte_payload():
    keypair = Keypair.random()
    preimage = build_mint_preimage_v2(**_golden_kwargs())
    assert len(preimage) == MINT_PREIMAGE_V2_PAYMENT_LEN == 237

    signature = keypair.sign(hashlib.sha256(preimage).digest())
    truncated = hashlib.sha256(preimage[:173]).digest()

    # A tag-2 authorization is never a 173-byte digest: truncating the payment
    # suffix must invalidate the signature.
    with pytest.raises(BadSignatureError):
        Keypair.from_public_key(keypair.public_key).verify(truncated, signature)


def test_network_id_is_sha256_of_the_passphrase():
    assert network_id_from_passphrase(TESTNET_PASSPHRASE) == TESTNET_NETWORK_ID
    assert network_id_from_passphrase(TESTNET_PASSPHRASE) != network_id_from_passphrase(
        "Public Global Stellar Network ; September 2015"
    )


def test_legacy_v1_layout_is_not_the_v2_digest():
    # The v1 message was amount|price|nonce|uid|contract-address-XDR. A v2
    # signature must never verify against it.
    v1 = (
        (10).to_bytes(16, "little", signed=True)
        + (1000).to_bytes(16, "little", signed=True)
        + (7).to_bytes(8, "little")
        + (1).to_bytes(8, "little")
        + CONTRACT.encode()
    )
    v1_digest = hashlib.sha256(v1).digest()

    assert v1_digest != mint_preimage_v2_hash(**_golden_kwargs())


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount", 2**127),
        ("amount", -(2**127) - 1),
        ("total_payment", 2**127),
        ("nonce", -1),
        ("nonce", 2**64),
        ("expires_at", -1),
        ("expires_at", 2**64),
        ("function", 3),
        ("quote_id", "00" * 15),
        ("payment_token", bytes(31)),
        ("payment_token", bytes(33)),
        ("treasury", bytes(31)),
        ("treasury", bytes(33)),
    ],
)
def test_preimage_rejects_out_of_range_values(field, value):
    kwargs = _golden_kwargs()
    kwargs[field] = value
    if field == "function":
        kwargs.pop("payment_token", None)
        kwargs.pop("treasury", None)
    with pytest.raises(PreimageError):
        build_mint_preimage_v2(**kwargs)


# ---------------------------------------------------------------------------
# Nonce
# ---------------------------------------------------------------------------


def test_strict_nonce_parses_a_u64(monkeypatch):
    monkeypatch.setattr(
        stellar_utils,
        "simulate_soroban_call",
        lambda **kwargs: scval.to_uint64(42).to_xdr(),
    )
    assert get_user_nonce_strict(CALLER, CONTRACT) == 42


@pytest.mark.parametrize("returned", [None, "not-an-xdr", scval.to_bool(True).to_xdr()])
def test_strict_nonce_fails_closed_on_missing_or_unparseable(monkeypatch, returned):
    monkeypatch.setattr(
        stellar_utils, "simulate_soroban_call", lambda **kwargs: returned
    )
    with pytest.raises(NonceUnavailableError):
        get_user_nonce_strict(CALLER, CONTRACT)


def test_nonce_read_retries_are_bounded(monkeypatch):
    calls = {"count": 0}

    def failing(**kwargs):
        calls["count"] += 1
        raise RuntimeError("rpc down")

    monkeypatch.setattr(stellar_utils, "simulate_soroban_call", failing)
    monkeypatch.setattr(signed_mint.time, "sleep", lambda _seconds: None)

    with pytest.raises(NonceUnavailableError):
        read_nonce_with_retries(CALLER, CONTRACT, attempts=3, delay=0)

    assert calls["count"] == 3


# ---------------------------------------------------------------------------
# Endpoint: seed + auth + stub signing dependencies
# ---------------------------------------------------------------------------


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def seed(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = CALLER
    user = models_user.User(
        email=f"mint-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=wallet,
        date_created=_now(),
        date_modified=_now(),
    )
    invest = models_invest.Invest(
        slug=f"mint-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Mint Test",
        title="Mint Test",
        summary="summary",
        description="description",
        file="file.png",
        file_top="file.png",
        risk=1,
        is_important=False,
        hide_time_data=False,
        hide_date_start_round=False,
        hide_date_end_round=False,
        hide_profit_estimated=False,
        hide_risk=False,
        hide_value_round=False,
        hide_num_tokens=False,
        contract_address=CONTRACT,
        date_created=_now(),
    )
    session.add_all([user, invest])
    session.flush()

    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=user.id,
        invest_id=invest.id,
        kind="crypto",
        status="created",
        amount=10,
        unit_price=100,
        total_payment=1000,
        payment_token="native",
        treasury_address=TREASURY,
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=wallet,
        country="ES",
        date_created=_now(),
        date_modified=_now(),
    )
    session.add(order)
    session.commit()

    ids = (user.id, invest.id, order.id)
    session.close()

    yield {"user_id": ids[0], "invest_id": ids[1], "order_id": ids[2], "wallet": wallet}

    cleanup = SessionLocal()
    cleanup.query(models_security.MintQuote).filter(
        models_security.MintQuote.order_id == ids[2]
    ).delete()
    cleanup.query(models_security.InvestOrder).filter(
        models_security.InvestOrder.id == ids[2]
    ).delete()
    cleanup.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids[1]
    ).delete()
    cleanup.query(models_user.User).filter(models_user.User.id == ids[0]).delete()
    cleanup.commit()
    cleanup.close()


@pytest.fixture
def as_investor(app, seed):
    token = _create_access_token(
        {
            "id": str(seed["user_id"]),
            "role": roles.ROLE_USER,
            "email": "investor@example.com",
            "name": "Investor",
            "kyc_valid": 1,
            "language": "es",
        },
        timedelta(minutes=10),
    )
    seed["headers"] = {"Authorization": f"Bearer {token}"}
    return seed


@pytest.fixture
def signer(monkeypatch):
    keypair = Keypair.random()

    class _Vault:
        def get_invest_signer(self, _invest_id):
            return keypair.secret

    monkeypatch.setattr(signed_mint, "get_vault_client", lambda: _Vault())
    # The happy paths below run against a treasury that exists on chain. The
    # check itself is exercised by the unfunded-treasury tests, which drive the
    # real helper through `blockchain.nft_utils`.
    monkeypatch.setattr(signed_mint, "_require_relayer_funds", lambda _address: None)
    monkeypatch.setattr(
        signed_mint, "get_user_nonce_strict", lambda caller, contract: 7
    )
    monkeypatch.setattr(
        compliance,
        "check_compliance_with_country",
        lambda wallet, registry, level: True,
    )
    monkeypatch.setattr(
        compliance,
        "get_compliance_record",
        lambda caller, registry, wallet: {
            "status": "Verified",
            "level": 1,
            "expires_at": 2000000000,
            "country_code": "ES",
        },
    )
    monkeypatch.setattr(signed_mint.time, "sleep", lambda _seconds: None)
    return keypair


def _create_quote(client, order_id, headers):
    response = client.post(
        "/v1/private/mint/quote", json={"order_id": order_id}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _sign(client, quote_id, headers):
    return client.post(
        "/v1/private/mint/sign", json={"quote_id": quote_id}, headers=headers
    )


def _consumed(quote_id):
    session = SessionLocal()
    stored = (
        session.query(models_security.MintQuote)
        .filter(models_security.MintQuote.quote_id == quote_id)
        .one()
    )
    consumed_at = stored.consumed_at
    session.close()
    return consumed_at


# ---------------------------------------------------------------------------
# Endpoint: happy path
# ---------------------------------------------------------------------------


def test_sign_returns_a_verifiable_v2_signature(client, as_investor, signer):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])
    assert quote["total_payment"] == 1000
    assert quote["payment_token"].startswith("C")
    assert quote["treasury"] == TREASURY

    response = _sign(client, quote["quote_id"], as_investor["headers"])
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["amount"] == 10
    assert body["total_payment"] == 1000
    assert body["nonce"] == 7
    assert body["function"] == "user_mint_with_token"
    assert body["function_tag"] == FUNCTION_USER_MINT_WITH_TOKEN
    assert body["payment_token"] == quote["payment_token"]
    assert body["treasury"] == TREASURY
    assert body["caller"] == as_investor["wallet"]
    assert body["signer_public_key"] == StrKey.decode_ed25519_public_key(
        signer.public_key
    ).hex()

    digest = mint_preimage_v2_hash(
        network_id=bytes.fromhex(body["network_id"]),
        contract_id=raw_contract_id(body["contract"]),
        caller=raw_account_id(body["caller"]),
        function=body["function_tag"],
        amount=body["amount"],
        total_payment=body["total_payment"],
        quote_id=body["quote_id"],
        nonce=body["nonce"],
        expires_at=body["expires_at"],
        payment_token=raw_contract_id(body["payment_token"]),
        treasury=raw_account_id(body["treasury"]),
    )
    # Raises if the signature does not cover these exact bytes.
    Keypair.from_public_key(signer.public_key).verify(
        digest, bytes.fromhex(body["signature"])
    )

    session = SessionLocal()
    stored = (
        session.query(models_security.MintQuote)
        .filter(models_security.MintQuote.quote_id == quote["quote_id"])
        .one()
    )
    assert stored.consumed_at is not None
    session.close()


def test_signed_expires_at_matches_the_persisted_row(client, as_investor, signer):
    """The `expires_at` in the signature is the one on the row, and it is 15 min out.

    The contract checks it against the ledger clock, so a client that is handed a
    different number from the one that was signed can only fail on chain after
    the wallet has already paid for the `approve`.
    """
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    response = _sign(client, quote["quote_id"], as_investor["headers"])
    assert response.status_code == 200, response.text
    body = response.json()

    session = SessionLocal()
    stored = (
        session.query(models_security.MintQuote)
        .filter(models_security.MintQuote.quote_id == quote["quote_id"])
        .one()
    )
    persisted = calendar.timegm(stored.expires_at.utctimetuple())
    issued_at = calendar.timegm(stored.date_created.utctimetuple())
    session.close()

    assert body["expires_at"] == persisted == quote["expires_at"]
    assert persisted - issued_at == quotes.DEFAULT_QUOTE_TTL_SECONDS


def test_sign_quote_is_single_use(client, as_investor, signer):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])
    assert _sign(client, quote["quote_id"], as_investor["headers"]).status_code == 200

    second = _sign(client, quote["quote_id"], as_investor["headers"])
    assert second.status_code == 409
    assert "signature" not in second.json()


def test_unknown_quote_returns_404(client, as_investor, signer):
    response = _sign(client, "0" * 32, as_investor["headers"])

    assert response.status_code == 404
    assert "signature" not in response.json()


# ---------------------------------------------------------------------------
# Endpoint: the treasury must exist on chain before anything is signed
#
# `user_mint_with_token` reads `balance(treasury)` before pulling the payment,
# so a treasury that was never funded makes the mint revert with the SAC's
# `AccountMissingError` (#6) after the investor has already signed and paid for
# the `approve`. These tests drive the real helper through `blockchain.nft_utils`
# so the 404 -> 409 mapping is exercised, not mocked away.
# ---------------------------------------------------------------------------


def _use_the_real_treasury_check(monkeypatch):
    """Undo the fixture's 'treasury is funded' stub."""
    monkeypatch.setattr(
        signed_mint, "_require_relayer_funds", nft_utils._require_relayer_funds
    )


class _HorizonNotFound:
    """The minimum `NotFoundError` needs: `text`, `status_code` and `json()`."""

    status_code = 404
    text = '{"status": 404, "title": "Resource Missing"}'

    def json(self):
        return {"status": 404, "title": "Resource Missing"}


def test_missing_treasury_returns_409_and_leaves_the_quote_unused(
    client, as_investor, signer, monkeypatch
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    _use_the_real_treasury_check(monkeypatch)

    def never_funded(_address):
        raise NotFoundError(_HorizonNotFound())

    monkeypatch.setattr(nft_utils, "get_spendable_xlm_balance", never_funded)

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 409
    body = response.json()
    assert "signature" not in body
    # The operator has to know which account to fund.
    assert TREASURY in body["detail"]
    assert body["error_code"].startswith(
        "invest_relayer_account_is_not_funded_on_the_network"
    )
    # Nothing irreversible happened: the quote is still claimable.
    assert _consumed(quote["quote_id"]) is None


def test_treasury_below_the_fee_floor_returns_409(
    client, as_investor, signer, monkeypatch
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    _use_the_real_treasury_check(monkeypatch)
    monkeypatch.setattr(
        nft_utils, "get_spendable_xlm_balance", lambda _address: Decimal("0")
    )

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 409
    body = response.json()
    assert "signature" not in body
    assert TREASURY in body["detail"]
    assert body["error_code"].startswith(
        "invest_relayer_has_insufficient_xlm_to_pay_the_mint_fee"
    )
    assert _consumed(quote["quote_id"]) is None


def test_funded_treasury_signs_and_consumes_the_quote(
    client, as_investor, signer, monkeypatch
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    _use_the_real_treasury_check(monkeypatch)
    monkeypatch.setattr(
        nft_utils, "get_spendable_xlm_balance", lambda _address: Decimal("100")
    )

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 200, response.text
    assert response.json()["signature"]
    assert _consumed(quote["quote_id"]) is not None


# ---------------------------------------------------------------------------
# Endpoint: nonce fails closed
# ---------------------------------------------------------------------------


def test_nonce_rpc_failure_returns_503_and_no_signature(
    client, as_investor, signer, monkeypatch
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])
    monkeypatch.setattr(
        signed_mint, "get_user_nonce_strict", stellar_utils.get_user_nonce_strict
    )

    def rpc_down(**kwargs):
        raise RuntimeError("rpc unreachable")

    monkeypatch.setattr(stellar_utils, "simulate_soroban_call", rpc_down)

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 503
    assert "signature" not in response.json()

    session = SessionLocal()
    stored = (
        session.query(models_security.MintQuote)
        .filter(models_security.MintQuote.quote_id == quote["quote_id"])
        .one()
    )
    assert stored.consumed_at is None
    session.close()


def test_unparseable_nonce_returns_503_and_logs(
    client, as_investor, signer, monkeypatch, caplog
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])
    monkeypatch.setattr(
        signed_mint, "get_user_nonce_strict", stellar_utils.get_user_nonce_strict
    )
    monkeypatch.setattr(
        stellar_utils, "simulate_soroban_call", lambda **kwargs: "not-an-xdr"
    )

    with caplog.at_level("ERROR"):
        response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 503
    assert "signature" not in response.json()
    assert any("Unparseable nonce" in record.message for record in caplog.records)


# ---------------------------------------------------------------------------
# Endpoint: compliance gate
# ---------------------------------------------------------------------------


def test_non_compliant_wallet_denied_before_signing(
    client, as_investor, signer, monkeypatch
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])
    monkeypatch.setattr(
        compliance,
        "check_compliance_with_country",
        lambda wallet, registry, level: False,
    )

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 403
    assert "signature" not in response.json()

    session = SessionLocal()
    user = (
        session.query(models_user.User)
        .filter(models_user.User.id == as_investor["user_id"])
        .one()
    )
    assert user.kyc_valid == 3
    stored = (
        session.query(models_security.MintQuote)
        .filter(models_security.MintQuote.quote_id == quote["quote_id"])
        .one()
    )
    assert stored.consumed_at is None
    session.close()


def test_compliance_lookup_failure_returns_503(
    client, as_investor, signer, monkeypatch
):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    def registry_down(*args, **kwargs):
        raise RuntimeError("registry unreachable")

    monkeypatch.setattr(
        compliance, "check_compliance_with_country", registry_down
    )

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 503
    assert "signature" not in response.json()


# ---------------------------------------------------------------------------
# Endpoint: addresses come from the order, substitution refuses to sign
# ---------------------------------------------------------------------------


def test_substituted_treasury_refuses_to_sign(client, as_investor, signer):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    session = SessionLocal()
    order = (
        session.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == as_investor["order_id"])
        .one()
    )
    order.treasury_address = Keypair.random().public_key
    session.commit()
    session.close()

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 409
    assert "signature" not in response.json()
    assert _consumed(quote["quote_id"]) is None


def test_substituted_payment_token_refuses_to_sign(client, as_investor, signer):
    quote = _create_quote(client, as_investor["order_id"], as_investor["headers"])

    session = SessionLocal()
    order = (
        session.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == as_investor["order_id"])
        .one()
    )
    order.payment_token = StrKey.encode_contract(bytes([0x99]) * 32)
    session.commit()
    session.close()

    response = _sign(client, quote["quote_id"], as_investor["headers"])

    assert response.status_code == 409
    assert "signature" not in response.json()
    assert _consumed(quote["quote_id"]) is None
