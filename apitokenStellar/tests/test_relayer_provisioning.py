"""The invest treasury (relayer) key: created once, adopted afterwards, fail closed.

The relayer funds and signs custodial mints and is the treasury a self-service
purchase pays, so an invest without one is deployed but unsellable. These tests
pin the three properties the provisioning must have:

* a new invest gets a key automatically (no seed restart, no manual step),
* provisioning is create-or-adopt: a second call never rotates the key, because
  the account holds the investment's balance,
* a Vault failure fails closed and leaves no order behind, and the secret never
  reaches a response or a log line.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import hvac
import pytest
from fastapi import HTTPException
from stellar_sdk import Keypair

from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import orders, quotes
from vault.vault_client import SecretBackendError, SecretNotFoundError, VaultClient

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Vault client: compare-and-swap semantics
# ---------------------------------------------------------------------------


class _KvV2:
    """Minimal stand-in for the KV v2 endpoint, with Vault's CAS behaviour."""

    def __init__(self):
        self.store = {}
        self.writes = []

    def read_secret_version(self, path, mount_point, raise_on_deleted_version=False):
        if path not in self.store:
            raise hvac.exceptions.InvalidPath("no value")
        return {"data": {"data": {"value": self.store[path]}}}

    def create_or_update_secret(self, path, secret, mount_point, cas=None):
        self.writes.append((path, cas))
        if cas == 0 and path in self.store:
            # What Vault answers when the entry already exists.
            raise Exception("check-and-set parameter did not match the current version")
        self.store[path] = secret["value"]


def _client_with(kv) -> VaultClient:
    """A real VaultClient over a stubbed transport (no Vault process needed)."""
    client = VaultClient.__new__(VaultClient)  # bypass _build_client on purpose
    client.client = SimpleNamespace(secrets=SimpleNamespace(kv=SimpleNamespace(v2=kv)))
    return client


def test_ensure_relayer_creates_once_with_cas_and_never_rotates():
    """First call creates; the second adopts. One write, always `cas=0`."""
    kv = _KvV2()
    vault = _client_with(kv)

    first, created = vault.ensure_invest_relayer(13, lambda: Keypair.random().secret)
    assert created is True
    assert Keypair.from_secret(first).public_key.startswith("G")

    second, created_again = vault.ensure_invest_relayer(
        13, lambda: Keypair.random().secret
    )
    assert created_again is False
    assert second == first
    assert [cas for _path, cas in kv.writes] == [0]
    assert kv.store["eara/invests/13/relayer"] == first


def test_ensure_relayer_adopts_the_winner_of_a_race():
    """A concurrent writer that got there first is adopted, not overwritten."""
    winner = Keypair.random().secret

    class _Race(_KvV2):
        def __init__(self):
            super().__init__()
            self.reads = 0

        def read_secret_version(self, path, mount_point, raise_on_deleted_version=False):
            self.reads += 1
            if self.reads == 1:
                raise hvac.exceptions.InvalidPath("absent a moment ago")
            return {"data": {"data": {"value": winner}}}

        def create_or_update_secret(self, path, secret, mount_point, cas=None):
            raise Exception("check-and-set parameter did not match the current version")

    vault = _client_with(_Race())
    secret, created = vault.ensure_invest_relayer(7, lambda: Keypair.random().secret)

    assert created is False
    assert secret == winner


def test_ensure_relayer_maps_an_unreachable_vault_to_a_backend_error():
    class _Down(_KvV2):
        def read_secret_version(self, path, mount_point, raise_on_deleted_version=False):
            raise ConnectionError("connection refused")

    with pytest.raises(SecretBackendError):
        _client_with(_Down()).ensure_invest_relayer(13, lambda: Keypair.random().secret)


# ---------------------------------------------------------------------------
# Service layer: the purchase path provisions and reuses
# ---------------------------------------------------------------------------


class _ServiceVault:
    """Service-level fake: empty until something asks for the key."""

    def __init__(self):
        self.secret = None
        self.created = 0

    def get_invest_relayer_address(self, _invest_id):
        if self.secret is None:
            raise SecretNotFoundError("eara/invests/x/relayer")
        return Keypair.from_secret(self.secret).public_key

    def ensure_invest_relayer(self, _invest_id, factory):
        if self.secret is not None:
            return self.secret, False
        self.secret = factory()
        self.created += 1
        return self.secret, True


class _DownVault:
    def get_invest_relayer_address(self, _invest_id):
        raise SecretBackendError("eara/invests/x/relayer", "connection refused")

    def ensure_invest_relayer(self, _invest_id, factory):
        raise SecretBackendError("eara/invests/x/relayer", "connection refused")


class _StillMissingVault(_ServiceVault):
    """Read keeps failing after the write: the 409 mapping, not a 500."""

    def get_invest_relayer_address(self, _invest_id):
        raise SecretNotFoundError("eara/invests/x/relayer")


@pytest.fixture
def seeded(migrated_database, monkeypatch):
    monkeypatch.setattr(
        "api.v1.services.pricing.get_api_crypto_fiat_price", lambda *a, **k: 1.0
    )

    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"treasury-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=Keypair.random().public_key,
    )
    invest = models_invest.Invest(
        slug=f"treasury-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Treasury Test",
        title="Treasury Test",
        summary="summary",
        description="description",
        file="file.png",
        file_top="file.png",
        risk=1,
        is_important=False,
        contract_address=CONTRACT,
        date_created=_now(),
    )
    session.add_all([user, invest])
    session.flush()
    session.add_all(
        [
            models_invest.InvestMintPhases(
                invest_id=invest.id,
                phase="round-1",
                is_private=False,
                create_active=True,
                max_tokens=100,
                pay_with_eth=False,
                price_eth_wey="0",
                price_fiat=10000,
                symbol_fiat="EUR",
                num_tokens_min_to_buy=1,
                date_start=_now() - timedelta(days=1),
                date_end=_now() + timedelta(days=1),
                date_created=_now(),
                fee_percent=0.0,
            ),
            models_invest.InvestMintERC20Tokens(
                invest_id=invest.id,
                token_symbol="XLM",
                token_decimals=0,
                token_address="native",
                date_created=_now(),
            ),
        ]
    )
    session.commit()
    ids = {
        "user_id": user.id,
        "invest_id": invest.id,
        "wallet": user.wallet_address,
    }
    session.close()

    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_security.MintQuote).filter(
        models_security.MintQuote.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.InvestOrder).filter(
        models_security.InvestOrder.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestPhaseQuota).filter(
        models_invest.InvestPhaseQuota.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestMintERC20Tokens).filter(
        models_invest.InvestMintERC20Tokens.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestMintPhases).filter(
        models_invest.InvestMintPhases.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def _create_order(db, seeded, tokens=2):
    return orders.create_order(
        db,
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        num_tokens=tokens,
        kind=orders.CRYPTO_KIND,
    )


def test_new_invest_order_provisions_the_relayer(seeded, monkeypatch):
    """No relayer yet -> the purchase path creates it and snapshots the address."""
    vault = _ServiceVault()
    monkeypatch.setattr(orders, "get_vault_client", lambda: vault)

    session = SessionLocal()
    try:
        order, _residual = _create_order(session, seeded)
        session.commit()
        expected = Keypair.from_secret(vault.secret).public_key
        assert vault.created == 1
        assert order.treasury_address == expected
    finally:
        session.close()


def test_second_purchase_reuses_the_treasury(seeded, monkeypatch):
    """A second order adopts the key: no rotation, same treasury address."""
    vault = _ServiceVault()
    monkeypatch.setattr(orders, "get_vault_client", lambda: vault)

    session = SessionLocal()
    try:
        first, _ = _create_order(session, seeded)
        session.commit()
        second, _ = _create_order(session, seeded)
        session.commit()
        assert vault.created == 1
        assert second.treasury_address == first.treasury_address
    finally:
        session.close()


def test_crypto_quote_resolves_the_treasury(seeded, monkeypatch):
    """A quote carries the derived treasury; nothing raises "not provisioned"."""
    vault = _ServiceVault()
    monkeypatch.setattr(orders, "get_vault_client", lambda: vault)

    session = SessionLocal()
    try:
        order, residual = _create_order(session, seeded)
        quote = quotes.create_quote(
            session,
            order=order,
            wallet_address=seeded["wallet"],
            rounding_residual=residual,
        )
        session.commit()

        expected = Keypair.from_secret(vault.secret).public_key
        assert quote.treasury_address == expected
        assert order.treasury_address == expected
    finally:
        session.close()


def test_unreachable_vault_fails_closed_without_an_order(seeded, monkeypatch):
    """Vault down -> 503 and no order row; the purchase never starts."""
    monkeypatch.setattr(orders, "get_vault_client", lambda: _DownVault())

    session = SessionLocal()
    try:
        with pytest.raises(HTTPException) as excinfo:
            _create_order(session, seeded)
        assert excinfo.value.status_code == 503
        session.rollback()
        assert (
            session.query(models_security.InvestOrder)
            .filter(models_security.InvestOrder.invest_id == seeded["invest_id"])
            .count()
            == 0
        )
    finally:
        session.close()


def test_secret_that_stays_missing_fails_closed_with_409(seeded, monkeypatch):
    """A key that cannot be read after the write is a 409, never a 500."""
    monkeypatch.setattr(orders, "get_vault_client", lambda: _StillMissingVault())

    session = SessionLocal()
    try:
        with pytest.raises(HTTPException) as excinfo:
            _create_order(session, seeded)
        assert excinfo.value.status_code == 409
        assert "not provisioned" in str(excinfo.value.detail)
        session.rollback()
        assert (
            session.query(models_security.InvestOrder)
            .filter(models_security.InvestOrder.invest_id == seeded["invest_id"])
            .count()
            == 0
        )
    finally:
        session.close()


def test_the_secret_never_reaches_a_response_or_a_log(seeded, monkeypatch, caplog):
    """Only the path and the public address are ever logged or returned."""
    caplog.set_level(logging.DEBUG)
    vault = _ServiceVault()
    monkeypatch.setattr(orders, "get_vault_client", lambda: vault)

    session = SessionLocal()
    try:
        order, _ = _create_order(session, seeded)
        session.commit()
        secret = vault.secret
        assert secret

        public = Keypair.from_secret(secret).public_key
        assert order.treasury_address == public
        assert secret not in caplog.text
        assert secret not in repr(order.__dict__)
    finally:
        session.close()

    # The failure path must not echo a backend detail either: the client sees a
    # fixed message, and nothing about the key.
    class _Leaky(_ServiceVault):
        def ensure_invest_relayer(self, _invest_id, factory):
            raise SecretBackendError("eara/invests/x/relayer", "denied by policy")

    monkeypatch.setattr(orders, "get_vault_client", lambda: _Leaky())
    session = SessionLocal()
    try:
        with pytest.raises(HTTPException) as excinfo:
            _create_order(session, seeded)
        assert excinfo.value.detail == "server.Vault is unreachable"
        assert "denied by policy" not in caplog.text
    finally:
        session.close()
