"""Funding an invest treasury on testnet: friendbot only for missing accounts.

The treasury (relayer) pays for custodial mints, so `fund_treasury` is the
operational help for the one failure mode the backend reports as a 409. Its
contract is narrow and these tests pin it:

* it refuses outright on any network other than testnet,
* a missing account is created with the friendbot, then verified,
* an existing account is never sent to the friendbot (which only creates
  accounts), so it is either a no-op or an explicit "fund it yourself",
* `--dry-run` resolves and reports without touching the chain,
* a Vault outage fails closed, and the treasury key never reaches stdout or
  stderr.

Horizon, the friendbot and Vault are all stubbed: nothing here uses the network.
"""

from decimal import Decimal

import pytest
from stellar_sdk import Keypair
from stellar_sdk.exceptions import NotFoundError

import config
from process import fund_treasury
from vault.vault_client import SecretBackendError, SecretNotFoundError

INVEST_ID = 13


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _Vault:
    """Stands in for VaultClient; records which invest ids were resolved."""

    def __init__(self, address=None, error=None):
        self.address = address
        self.error = error
        self.calls = []

    def get_invest_relayer_address(self, invest_id):
        self.calls.append(invest_id)
        if self.error is not None:
            raise self.error
        return self.address


class _Horizon:
    """Sequence of balances; an exception instance is raised, not returned.

    The last entry repeats forever, so a test only spells out the transitions
    it cares about (missing -> funded).
    """

    def __init__(self, *balances):
        self.balances = list(balances)
        self.addresses = []

    def __call__(self, address):
        self.addresses.append(address)
        value = self.balances.pop(0) if len(self.balances) > 1 else self.balances[0]
        if isinstance(value, Exception):
            raise value
        return value


class _Response:
    def __init__(self, status_code=200, body=None, text=""):
        self.status_code = status_code
        self._body = body
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def _not_found(text="not found"):
    """Horizon's 404, with the response object its exception insists on."""
    return NotFoundError(_Response(status_code=404, body={}, text=text))


@pytest.fixture(autouse=True)
def _testnet(monkeypatch):
    """The suite runs as testnet; restoring is monkeypatch's job."""
    monkeypatch.setattr(config.settings, "STELLAR_NETWORK", "testnet")
    # Polling must not sleep in tests.
    monkeypatch.setattr(fund_treasury.time, "sleep", lambda _seconds: None)


def _install(monkeypatch, vault, horizon, friendbot=None, ledger=123):
    monkeypatch.setattr(fund_treasury, "get_vault_client", lambda: vault)
    monkeypatch.setattr(fund_treasury, "get_spendable_xlm_balance", horizon)
    if friendbot is not None:
        monkeypatch.setattr(fund_treasury.requests, "get", friendbot)
    monkeypatch.setattr(fund_treasury, "transaction_ledger", lambda _hash: ledger)
    return vault


def _friendbot_ok(tx_hash="deadbeef"):
    calls = []

    def get(url, timeout):
        calls.append(url)
        return _Response(body={"hash": tx_hash, "successful": True})

    get.calls = calls
    return get


# ---------------------------------------------------------------------------
# Network guard
# ---------------------------------------------------------------------------


def test_refuses_any_network_other_than_testnet(monkeypatch, capsys):
    monkeypatch.setattr(config.settings, "STELLAR_NETWORK", "mainnet")
    vault = _install(monkeypatch, _Vault("G" + "A" * 55), _Horizon(Decimal("10")))
    friendbot = _friendbot_ok()
    monkeypatch.setattr(fund_treasury.requests, "get", friendbot)

    assert fund_treasury.main([str(INVEST_ID)]) == 2

    captured = capsys.readouterr()
    assert "mainnet" in captured.err
    assert "testnet" in captured.err
    # Nothing was resolved and nothing was requested: the guard runs first.
    assert vault.calls == []
    assert friendbot.calls == []


def test_refuses_futurenet_before_resolving(monkeypatch, capsys):
    monkeypatch.setattr(config.settings, "STELLAR_NETWORK", "futurenet")
    vault = _install(monkeypatch, _Vault("G" + "A" * 55), _Horizon(Decimal("10")))

    assert fund_treasury.main([str(INVEST_ID), "--dry-run"]) == 2
    assert vault.calls == []
    assert "futurenet" in capsys.readouterr().err


def test_rejects_non_positive_invest_id(monkeypatch, capsys):
    vault = _install(monkeypatch, _Vault("G" + "A" * 55), _Horizon(Decimal("10")))

    assert fund_treasury.main(["0"]) == 2
    assert vault.calls == []
    assert "positive" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Missing account: friendbot, then verification
# ---------------------------------------------------------------------------


def test_new_account_is_created_by_friendbot_and_verified(monkeypatch, capsys):
    keypair = Keypair.random()
    vault = _install(
        monkeypatch,
        _Vault(keypair.public_key),
        _Horizon(_not_found("not found"), Decimal("9999"), Decimal("9999")),
        friendbot=_friendbot_ok("abc123"),
        ledger=6179216,
    )

    assert fund_treasury.main([str(INVEST_ID)]) == 0

    captured = capsys.readouterr()
    assert vault.calls == [INVEST_ID]
    assert keypair.public_key in captured.out
    assert "abc123" in captured.out
    assert "6179216" in captured.out
    assert "9999.0000000 XLM" in captured.out
    # The secret exists only in this test's closure; it must never be printed.
    assert keypair.secret not in captured.out
    assert keypair.secret not in captured.err


def test_friendbot_request_uses_the_address(monkeypatch):
    address = Keypair.random().public_key
    friendbot = _friendbot_ok()
    _install(
        monkeypatch,
        _Vault(address),
        _Horizon(_not_found("not found"), Decimal("10000")),
        friendbot=friendbot,
    )

    assert fund_treasury.main([str(INVEST_ID)]) == 0
    assert friendbot.calls == [f"https://friendbot.stellar.org/?addr={address}"]


def test_friendbot_rejection_is_a_clean_failure(monkeypatch, capsys):
    address = Keypair.random().public_key
    calls = []

    def refuse(url, timeout):
        calls.append(url)
        return _Response(
            status_code=400,
            body={"detail": "account already exists"},
            text='{"detail": "account already exists"}',
        )

    _install(monkeypatch, _Vault(address), _Horizon(_not_found("gone")), friendbot=refuse)

    assert fund_treasury.main([str(INVEST_ID)]) == 1
    captured = capsys.readouterr()
    assert len(calls) == 1
    assert "HTTP 400" in captured.err
    assert "account already exists" in captured.err


def test_friendbot_accepted_but_account_never_appears(monkeypatch, capsys):
    _install(
        monkeypatch,
        _Vault(Keypair.random().public_key),
        _Horizon(_not_found("still missing")),
        friendbot=_friendbot_ok(),
    )

    assert fund_treasury.main([str(INVEST_ID)]) == 1
    assert "still missing from Horizon" in capsys.readouterr().err


def test_ledger_lookup_failure_does_not_undo_the_funding(monkeypatch, capsys):
    _install(
        monkeypatch,
        _Vault(Keypair.random().public_key),
        _Horizon(_not_found("not found"), Decimal("9999")),
        friendbot=_friendbot_ok("abc123"),
    )
    monkeypatch.setattr(fund_treasury, "transaction_ledger", lambda _hash: None)

    assert fund_treasury.main([str(INVEST_ID)]) == 0
    assert "9999.0000000 XLM" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Existing account: never a faucet
# ---------------------------------------------------------------------------


def test_already_funded_treasury_is_untouched(monkeypatch, capsys):
    address = Keypair.random().public_key
    friendbot = _friendbot_ok()
    _install(monkeypatch, _Vault(address), _Horizon(Decimal("9999")), friendbot=friendbot)

    assert fund_treasury.main([str(INVEST_ID)]) == 0

    captured = capsys.readouterr()
    assert address in captured.out
    assert "9999.0000000 XLM" in captured.out
    assert "already funded" in captured.out
    assert friendbot.calls == []


def test_low_balance_explains_manual_funding(monkeypatch, capsys):
    address = Keypair.random().public_key
    friendbot = _friendbot_ok()
    _install(monkeypatch, _Vault(address), _Horizon(Decimal("0.1")), friendbot=friendbot)

    assert fund_treasury.main([str(INVEST_ID)]) == 3

    captured = capsys.readouterr()
    assert address in captured.out
    assert "0.1000000 XLM" in captured.out
    assert "only creates accounts" in captured.err
    assert "payment operation" in captured.err
    assert friendbot.calls == []


def test_min_xlm_override_changes_the_verdict(monkeypatch, capsys):
    _install(
        monkeypatch,
        _Vault(Keypair.random().public_key),
        _Horizon(Decimal("0.4")),
        friendbot=_friendbot_ok(),
    )

    assert fund_treasury.main([str(INVEST_ID), "--min-xlm", "0.1"]) == 0
    assert "already funded" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------


def test_dry_run_on_missing_account_plans_without_creating(monkeypatch, capsys):
    address = Keypair.random().public_key
    friendbot = _friendbot_ok()
    _install(monkeypatch, _Vault(address), _Horizon(_not_found("gone")), friendbot=friendbot)

    assert fund_treasury.main([str(INVEST_ID), "--dry-run"]) == 0

    captured = capsys.readouterr()
    assert address in captured.out
    assert "would create it with" in captured.out
    assert friendbot.calls == []


def test_dry_run_on_funded_account_reports_without_writing(monkeypatch, capsys):
    address = Keypair.random().public_key
    _install(monkeypatch, _Vault(address), _Horizon(Decimal("9999")))

    assert fund_treasury.main([str(INVEST_ID), "--dry-run"]) == 0
    assert "already funded" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Vault
# ---------------------------------------------------------------------------


def test_vault_unavailable_fails_closed(monkeypatch, capsys):
    vault = _Vault(error=SecretBackendError("auth", "connection refused"))
    _install(monkeypatch, vault, _Horizon())

    assert fund_treasury.main([str(INVEST_ID)]) == 1
    captured = capsys.readouterr()
    assert "Vault unavailable" in captured.err
    assert "connection refused" in captured.err
    assert vault.calls == [INVEST_ID]


def test_missing_relayer_key_is_not_silently_created(monkeypatch, capsys):
    vault = _install(
        monkeypatch,
        _Vault(error=SecretNotFoundError("eara/invests/13/relayer")),
        _Horizon(),
    )

    assert fund_treasury.main([str(INVEST_ID)]) == 1

    captured = capsys.readouterr()
    assert "provision_relayers" in captured.err
    assert "never creates or rotates keys" in captured.err
    # Read-only by construction: no ensure/create entry point is reachable.
    assert vault.calls == [INVEST_ID]


def test_horizon_failure_is_reported(monkeypatch, capsys):
    _install(
        monkeypatch,
        _Vault(Keypair.random().public_key),
        _Horizon(RuntimeError("horizon is down")),
    )

    assert fund_treasury.main([str(INVEST_ID)]) == 1
    assert "horizon is down" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Output hygiene
# ---------------------------------------------------------------------------


def test_help_documents_testnet_only(capsys):
    with pytest.raises(SystemExit) as excinfo:
        fund_treasury.main(["--help"])
    assert excinfo.value.code == 0
    assert "testnet only" in capsys.readouterr().out
