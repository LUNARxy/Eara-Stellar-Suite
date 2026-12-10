"""Fund one invest's treasury (relayer) account on Stellar TESTNET.

The relayer is the account that signs and pays for custodial mints, and the one
`user_mint` credits, so an invest whose treasury has no XLM cannot be sold. On
testnet a brand-new account can be created by the friendbot; an account that
already exists cannot, because the friendbot only ever creates accounts.

This command therefore does exactly one of three things, and never more:

  - account missing  -> create it with the testnet friendbot and verify it,
  - account funded   -> print address and balance, change nothing,
  - account low      -> explain that the friendbot does not apply and stop.

    cd apitokenStellar
    uv run python -m process.fund_treasury 13
    uv run python -m process.fund_treasury 13 --dry-run
    uv run python -m process.fund_treasury 13 --min-xlm 10

On the local stack the scoped Vault token lives in the API container, so use
`scripts/fund-treasury.sh 13` from the repository root instead; it runs this
module through `docker exec eara-api`.

The key is read from Vault and never rotated: the account holds the investment's
balance, and replacing the key would strand it. If the key is missing this
command refuses and names `process.provision_relayers`; it does not create one,
because a mistyped invest id would then mint an orphan treasury. Only the public
address, the spendable balance, the transaction hash and the ledger are printed:
never the secret, a Vault token or a credential.

Exit status:
    0  funded, or already funded (nothing to do), or a dry-run plan
    1  Vault, Horizon or friendbot failed; nothing was changed
    2  refused: STELLAR_NETWORK is not testnet, or bad usage
    3  account exists but its spendable balance is below the threshold, so it
       has to be funded from another account (the friendbot cannot do this)
"""

import argparse
import sys
import time
from decimal import Decimal
from typing import Optional

import requests
from stellar_sdk import Server
from stellar_sdk.exceptions import NotFoundError

from blockchain.nft_utils import MIN_RELAYER_XLM
from blockchain.stellar.stellar_utils import get_spendable_xlm_balance
from config import settings
from vault.vault_client import (
    SecretBackendError,
    SecretNotFoundError,
    get_vault_client,
)

# Public testnet friendbot. It creates accounts only and is not available on
# mainnet, which is why the network guard below runs before anything else.
FRIENDBOT_URL = "https://friendbot.stellar.org"
# A friendbot transaction lands in the next ledger (~5 s). Poll for a while
# rather than assume one ledger is enough under load.
FRIENDBOT_POLL_ATTEMPTS = 12
FRIENDBOT_POLL_INTERVAL_SECONDS = 2.0
HTTP_TIMEOUT_SECONDS = 30


class FriendbotError(RuntimeError):
    """The friendbot refused or failed; the account state is unchanged."""


def _network_name() -> str:
    """The network selected in config, read at call time so it stays testable."""
    return str(getattr(settings, "STELLAR_NETWORK", "") or "").strip().lower()


def read_spendable(address: str) -> Optional[Decimal]:
    """Spendable XLM, or None when Horizon says the account does not exist.

    Spending capacity, not the raw balance: the reserve is already deducted, so
    the figure printed here is what a mint fee can actually draw on.
    """
    try:
        return get_spendable_xlm_balance(address)
    except NotFoundError:
        return None


def call_friendbot(address: str) -> str:
    """Ask the testnet friendbot to create `address`; return the tx hash."""
    url = f"{FRIENDBOT_URL}/?addr={address}"
    try:
        response = requests.get(url, timeout=HTTP_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise FriendbotError(f"could not reach {FRIENDBOT_URL}: {exc}") from exc

    if response.status_code != 200:
        # The body is a short JSON error ({"detail": ...}); it never contains a
        # secret, but keep it to one line anyway.
        detail = " ".join(response.text.split())[:200]
        raise FriendbotError(
            f"friendbot returned HTTP {response.status_code}: {detail}"
        )

    try:
        body = response.json()
    except ValueError as exc:
        raise FriendbotError("friendbot returned a non-JSON body") from exc

    tx_hash = str(body.get("hash") or "")
    if not tx_hash:
        raise FriendbotError("friendbot response carried no transaction hash")
    return tx_hash


def wait_for_account(
    address: str,
    attempts: int = FRIENDBOT_POLL_ATTEMPTS,
    interval: float = FRIENDBOT_POLL_INTERVAL_SECONDS,
) -> Optional[Decimal]:
    """Poll Horizon until the account exists; None if it never appears."""
    for attempt in range(attempts):
        balance = read_spendable(address)
        if balance is not None:
            return balance
        if attempt + 1 < attempts:
            time.sleep(interval)
    return None


def transaction_ledger(tx_hash: str) -> Optional[int]:
    """Ledger that confirmed `tx_hash`, or None when Horizon cannot say.

    Read-only confirmation, kept best-effort on purpose: the authority on
    "the account is funded" is Horizon's account endpoint, so a failed
    transaction lookup downgrades the report, not the outcome.
    """
    try:
        tx = Server(settings.STELLAR_HORIZON_URL).transactions().transaction(
            tx_hash
        ).call()
    except Exception as exc:  # noqa: BLE001 - verification is best-effort
        print(f"  could not read transaction {tx_hash}: {exc}", file=sys.stderr)
        return None

    if not tx.get("successful", True):
        print(f"  transaction {tx_hash} was not successful", file=sys.stderr)
        return None
    return tx.get("ledger")


def _resolve_address(invest_id: int) -> str:
    """Public treasury address of `invest_id`, read from Vault (never rotated)."""
    return get_vault_client().get_invest_relayer_address(invest_id)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m process.fund_treasury",
        description="Fund one invest's treasury (relayer) account on Stellar testnet.",
        epilog=(
            "testnet only: refuses to run when STELLAR_NETWORK is not testnet. "
            "Never prints or rotates the treasury key."
        ),
    )
    parser.add_argument("invest_id", type=int, help="invest id whose treasury to fund")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="resolve the treasury and report what would happen, change nothing",
    )
    parser.add_argument(
        "--min-xlm",
        type=Decimal,
        default=MIN_RELAYER_XLM,
        metavar="XLM",
        help=(
            "spendable XLM below which the treasury counts as unfunded "
            f"(default: {MIN_RELAYER_XLM}, the backend's own mint threshold)"
        ),
    )
    args = parser.parse_args(argv)

    if args.invest_id <= 0:
        print(
            f"refusing: invest id must be positive, got {args.invest_id}",
            file=sys.stderr,
        )
        return 2

    network = _network_name()
    if network != "testnet":
        print(
            "refusing: STELLAR_NETWORK is "
            f"{network or 'unset'!r}; this command only funds testnet. "
            "It never sends a friendbot request or a payment on any other network.",
            file=sys.stderr,
        )
        return 2

    try:
        address = _resolve_address(args.invest_id)
    except SecretNotFoundError as exc:
        print(
            f"invest {args.invest_id}: no treasury key in Vault ({exc.secret_path}).",
            file=sys.stderr,
        )
        print(
            "Provision it first (python -m process.provision_relayers "
            f"--invest {args.invest_id}) or deploy the invest from the admin UI. "
            "This command never creates or rotates keys.",
            file=sys.stderr,
        )
        return 1
    except SecretBackendError as exc:
        print(f"Vault unavailable: {exc}", file=sys.stderr)
        return 1

    print(f"network: {network}")
    print(f"invest {args.invest_id} treasury: {address}")

    try:
        balance = read_spendable(address)
    except Exception as exc:  # noqa: BLE001 - Horizon failure is a hard stop
        print(f"Horizon error while reading {address}: {exc}", file=sys.stderr)
        return 1

    # ─── Account does not exist: the only case the friendbot can fix ──────────
    if balance is None:
        print("account: not found on Horizon")
        if args.dry_run:
            print(f"would create it with {FRIENDBOT_URL}/?addr={address}")
            return 0

        print(f"creating it with {FRIENDBOT_URL}")
        try:
            tx_hash = call_friendbot(address)
        except FriendbotError as exc:
            print(f"friendbot failed: {exc}", file=sys.stderr)
            return 1
        print(f"friendbot transaction: {tx_hash}")

        balance = wait_for_account(address)
        if balance is None:
            print(
                "friendbot accepted the request but the account is still missing "
                "from Horizon; re-run in a minute.",
                file=sys.stderr,
            )
            return 1

        ledger = transaction_ledger(tx_hash)
        if ledger is not None:
            print(f"confirmed in ledger {ledger}")
        print(f"spendable: {balance:.7f} XLM")
        if balance < args.min_xlm:
            # The friendbot funds 10,000 XLM, so this would mean a different
            # amount was sent. Report it instead of pretending success.
            print(
                f"warning: spendable balance is below --min-xlm {args.min_xlm}",
                file=sys.stderr,
            )
            return 3
        return 0

    # ─── Account exists: the friendbot cannot add funds to it ────────────────
    print(f"spendable: {balance:.7f} XLM (threshold {args.min_xlm})")
    if balance >= args.min_xlm:
        print("already funded; nothing to do")
        return 0

    print(
        "treasury is unfunded and the friendbot cannot help: it only creates "
        "accounts, and this one already exists.",
        file=sys.stderr,
    )
    print(
        "Fund it from another funded testnet account with a payment operation "
        "(for example the platform deploy account), or recreate the account "
        "if it holds nothing of value. Nothing was changed.",
        file=sys.stderr,
    )
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
