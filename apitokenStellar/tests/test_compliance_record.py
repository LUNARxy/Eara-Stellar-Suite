"""`get_compliance_record` parses both on-chain layouts.

The deployed registry at CC44…TAC was written before the current contract and
returns the legacy five-field record: `status` as `SCV_VEC [Symbol("Verified")]`
and no subject `epoch`. The parser used to read `status.u32` only, so a real,
verified record raised "unparseable compliance record" and every signed mint
with `expected_country` answered 503. The fixture below is a verbatim capture
of that RPC result.
"""

import json
from pathlib import Path

import pytest
from stellar_sdk import Address, scval
from stellar_sdk.xdr import SCVal

from blockchain.stellar import stellar_utils

FIXTURE = Path(__file__).parent / "fixtures" / "compliance_rpc_legacy_testnet.json"


@pytest.fixture(scope="module")
def legacy_rpc():
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def fake_rpc(monkeypatch):
    """Answer `simulate_soroban_call` with a canned XDR, bypassing the network."""

    def install(xdr):
        monkeypatch.setattr(
            stellar_utils, "simulate_soroban_call", lambda *a, **k: xdr
        )

    return install


ISSUER = "GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6"
WALLET = "GDAFCCSUHUVLOTCO74UK5POMKMY7EADCWWW3LY3TAACJEOJHHG6WPYQC"
REGISTRY = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"


def _hardened_record_xdr(status=None, epoch=7) -> str:
    """XDR of the hardened six-field record, as the repo contract serializes it."""
    return scval.to_struct(
        {
            "status": status or scval.to_vec([scval.to_symbol("Verified")]),
            "level": scval.to_uint32(1),
            "expires_at": scval.to_uint64(1827835652),
            "country_code": scval.to_symbol("ES"),
            "issuer": scval.to_address(ISSUER),
            "epoch": scval.to_uint32(epoch),
        }
    ).to_xdr()


def test_legacy_record_matches_the_captured_rpc(legacy_rpc, fake_rpc):
    captured = legacy_rpc["results"]["get_compliance"]
    fake_rpc(captured["result_xdr"])

    record = stellar_utils.get_compliance_record(
        legacy_rpc["wallet"], legacy_rpc["contract_id"], legacy_rpc["wallet"]
    )

    assert record == captured["decoded"]
    assert record["status"] == "Verified"
    assert record["country_code"] == "ES"
    assert record["epoch"] is None


def test_hardened_record_carries_epoch(fake_rpc):
    fake_rpc(_hardened_record_xdr())

    record = stellar_utils.get_compliance_record(WALLET, REGISTRY, WALLET)

    assert record == {
        "status": "Verified",
        "level": 1,
        "expires_at": 1827835652,
        "country_code": "ES",
        "epoch": 7,
        "issuer": ISSUER,
    }


def test_u32_status_index_is_still_accepted(fake_rpc):
    """Older tooling encoded the enum as its index; do not regress on it."""
    xdr = scval.to_struct(
        {
            "status": scval.to_uint32(1),
            "level": scval.to_uint32(1),
            "expires_at": scval.to_uint64(1827835652),
            "country_code": scval.to_symbol("ES"),
        }
    ).to_xdr()
    fake_rpc(xdr)

    record = stellar_utils.get_compliance_record(WALLET, REGISTRY, WALLET)

    assert record["status"] == "Verified"
    assert record["epoch"] is None
    assert record["issuer"] is None


@pytest.mark.parametrize(
    "xdr",
    [
        pytest.param(scval.to_uint32(1).to_xdr(), id="not-a-map"),
        pytest.param(
            scval.to_struct(
                {
                    "status": scval.to_vec([scval.to_symbol("Verified")]),
                    "level": scval.to_uint32(1),
                    "expires_at": scval.to_uint64(1827835652),
                }
            ).to_xdr(),
            id="missing-country",
        ),
        pytest.param(
            scval.to_struct(
                {
                    "status": scval.to_vec([scval.to_symbol("Verified")]),
                    "level": scval.to_symbol("one"),
                    "expires_at": scval.to_uint64(1827835652),
                    "country_code": scval.to_symbol("ES"),
                }
            ).to_xdr(),
            id="level-wrong-type",
        ),
        pytest.param(
            scval.to_struct(
                {
                    "status": scval.to_vec([scval.to_symbol("Approved")]),
                    "level": scval.to_uint32(1),
                    "expires_at": scval.to_uint64(1827835652),
                    "country_code": scval.to_symbol("ES"),
                }
            ).to_xdr(),
            id="unknown-status-name",
        ),
        pytest.param(
            scval.to_struct(
                {
                    "status": scval.to_uint32(9),
                    "level": scval.to_uint32(1),
                    "expires_at": scval.to_uint64(1827835652),
                    "country_code": scval.to_symbol("ES"),
                }
            ).to_xdr(),
            id="unknown-status-index",
        ),
    ],
)
def test_invalid_records_fail_closed(fake_rpc, xdr):
    fake_rpc(xdr)

    with pytest.raises(ValueError):
        stellar_utils.get_compliance_record(WALLET, REGISTRY, WALLET)


def test_missing_user_is_not_an_error(fake_rpc, monkeypatch):
    def not_found(*_args, **_kwargs):
        raise Exception("HostError: Error(Contract, #3) UserNotFound")

    monkeypatch.setattr(stellar_utils, "simulate_soroban_call", not_found)

    assert (
        stellar_utils.get_compliance_record(WALLET, REGISTRY, WALLET)
        is None
    )


def test_issuer_in_the_legacy_fixture_is_a_real_address(legacy_rpc):
    """Guard the fixture itself: it must stay the encoding a real RPC returned."""
    sc_val = SCVal.from_xdr(legacy_rpc["results"]["get_compliance"]["result_xdr"])
    issuer = [
        entry.val
        for entry in sc_val.map.sc_map
        if entry.key.sym.sc_symbol.decode() == "issuer"
    ][0]
    assert Address.from_xdr_sc_val(issuer).address == ISSUER


def test_assert_wallet_compliance_accepts_the_live_legacy_record(
    migrated_database, monkeypatch, legacy_rpc
):
    """The reported 503: the registry says Verified/ES, the parser said garbage."""
    import uuid

    from api.v1.database import SessionLocal
    from api.v1.models import models_user
    from api.v1.services import compliance

    captured = legacy_rpc["results"]["get_compliance"]

    def simulate(*_args, function_name, **_kwargs):
        if function_name == "check_compliance_with_country":
            return legacy_rpc["results"]["check_compliance_with_country"]["result_xdr"]
        assert function_name == "get_compliance"
        return captured["result_xdr"]

    monkeypatch.setattr(stellar_utils, "simulate_soroban_call", simulate)

    db = SessionLocal()
    user = models_user.User(
        email=f"legacy-{uuid.uuid4().hex}@example.test",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=legacy_rpc["wallet"],
    )
    db.add(user)
    db.commit()
    try:
        compliance.assert_wallet_compliance(
            db, user=user, expected_country="ES", contract_id=legacy_rpc["contract_id"]
        )
        db.refresh(user)
        assert user.kyc_valid == 1
    finally:
        db.query(models_user.User).filter(models_user.User.id == user.id).delete(
            synchronize_session=False
        )
        db.commit()
        db.close()
