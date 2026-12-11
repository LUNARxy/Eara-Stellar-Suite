"""Vault-backed storage for the secrets that sign on-chain operations.

Every key handled here authorises something on Stellar/Soroban, so the rules
are strict on purpose:

  - Reads never generate. A missing secret is `SecretNotFoundError`, not a
    freshly minted key: if the backend invented a replacement, the on-chain
    `signer_key` would silently stop matching and mints would fail on-chain
    instead of failing here with a clear message.
  - Reads never fall back to the database. A Vault outage raises
    `SecretBackendError`; falling back to a plaintext column would resurrect a
    key the operator believes is retired.
  - Writes are idempotent (create-or-update), so rotation is just a store.
  - Creation only happens through `ensure_invest_signer` / `ensure_invest_relayer`
    with `cas=0`: the key is written once, when it is absent, and every later
    caller adopts it. Nothing else mints a key behind an operator's back.
  - A denied read is explicit (`SecretPermissionError`) and never falls back to
    another source. The token is per workload: the API, the seed job and a
    deployment worker each get their own policy (docker/vault/policies), so a
    compromise of one cannot read the others' paths. `VAULT_TOKEN_FILE` lets a
    container take its token from a mounted secret instead of the environment.

Secret naming is path-based, one KV v2 entry per key:

    secret/data/eara/invests/{invest_id}/signer    # Ed25519 that signs user_mint
    secret/data/eara/invests/{invest_id}/relayer   # Soroban tx sender for custodial mints
    secret/data/eara/platform/deploy               # pays contract deploy fees
    secret/data/eara/platform/compliance-admin     # trusted-issuer key of the Compliant-ID registry

The value stored under each path is a single field, `value`, holding either a
Stellar Strkey seed (`S...`) or, for the global keys, whatever the caller
supplies.
"""

import logging
import os
import threading
from typing import Callable, Tuple

import hvac

import config

# KV v2 nests the real payload under data/data.
_KV_MOUNT = "secret"
_BASE_PATH = "eara"


class SecretNotFoundError(Exception):
    """The secret was never provisioned (or was deleted)."""

    def __init__(self, secret_path: str):
        self.secret_path = secret_path
        super().__init__(f"Secret '{secret_path}' not found in Vault")


class SecretBackendError(Exception):
    """Vault is unreachable, sealed, or rejected the operation.

    This is a hard failure. Callers must not substitute a database value.
    """

    def __init__(self, secret_path: str, detail: str = ""):
        self.secret_path = secret_path
        self.detail = detail
        super().__init__(f"Vault backend error for secret '{secret_path}': {detail}")


class SecretPermissionError(SecretBackendError):
    """The token authenticates but its policy does not allow this operation.

    Kept as a subclass so every existing `except SecretBackendError` handler
    still treats it as a hard 503-style failure, while the message names the
    actual cause. A denied read must never silently fall back to another source
    (task 12.1).
    """

    def __init__(self, secret_path: str, detail: str = ""):
        super().__init__(secret_path, f"permission denied: {detail}".rstrip(": "))


class VaultClient:
    """Thin wrapper over hvac with the read/write semantics described above."""

    def __init__(self):
        self.client = self._build_client()

    def _build_client(self) -> hvac.Client:
        # Vault's own client honours VAULT_ADDR/VAULT_TOKEN, and that is what
        # docker compose sets. Those win over the HVAC_* names from the .env
        # template, whose HVAC_URL default points at localhost and would be
        # wrong from another container.
        url = os.environ.get("VAULT_ADDR") or config.HVAC_URL
        if not url:
            raise SecretBackendError("auth", "neither VAULT_ADDR nor HVAC_URL is configured")

        client = hvac.Client(url=url)

        # A token is the simplest way in for local development; userpass is what
        # a real deployment uses. Support both so the same code runs in the dev
        # stack and against a configured Vault.
        #
        # `VAULT_TOKEN_FILE` is preferred over `VAULT_TOKEN` in production: a
        # container gets its token as a mounted secret file instead of an
        # environment variable, so it never shows up in `docker inspect`, the
        # process environment or a crash dump.
        token = config.HVAC_TOKEN or os.environ.get("VAULT_TOKEN", "")
        if not token:
            token = self._token_from_file(os.environ.get("VAULT_TOKEN_FILE", ""))
        if token:
            client.token = token
        elif config.HVAC_USER and config.HVAC_PASSWORD:
            try:
                client.auth.userpass.login(
                    username=config.HVAC_USER,
                    password=config.HVAC_PASSWORD,
                )
            except Exception as exc:  # hvac raises bare exceptions
                raise SecretBackendError("auth", str(exc)) from exc
        else:
            raise SecretBackendError(
                "auth",
                "no credential configured: set VAULT_TOKEN, VAULT_TOKEN_FILE "
                "or HVAC_TOKEN, or HVAC_USER/HVAC_PASSWORD",
            )

        return client

    @staticmethod
    def _token_from_file(path: str) -> str:
        """Read a Vault token from a mounted secret file (task 12.1).

        A missing or unreadable file is a backend error, not an empty token:
        falling through to anonymous access would turn a provisioning mistake
        into an opaque 403 later.
        """
        if not path:
            return ""
        try:
            with open(path, "r", encoding="utf-8") as handle:
                value = handle.read().strip()
        except OSError as exc:
            raise SecretBackendError("auth", f"cannot read VAULT_TOKEN_FILE: {exc}") from exc
        if not value:
            # An empty mounted file is a provisioning mistake. Falling through to
            # anonymous access would surface it as an opaque 403 much later.
            raise SecretBackendError("auth", "VAULT_TOKEN_FILE is empty")
        return value

    # ─── Paths ────────────────────────────────────────────────────────────────

    @staticmethod
    def invest_signer_path(invest_id: int) -> str:
        return f"{_BASE_PATH}/invests/{invest_id}/signer"

    @staticmethod
    def invest_relayer_path(invest_id: int) -> str:
        return f"{_BASE_PATH}/invests/{invest_id}/relayer"

    @staticmethod
    def platform_deploy_path() -> str:
        return f"{_BASE_PATH}/platform/deploy"

    @staticmethod
    def platform_compliance_admin_path() -> str:
        return f"{_BASE_PATH}/platform/compliance-admin"

    # ─── Invest-scoped keys ───────────────────────────────────────────────────

    def get_invest_signer(self, invest_id: int) -> str:
        """Ed25519 secret the backend signs user_mint messages with.

        The contract stores one SignerKey per instance, so this is per invest
        and not per phase.
        """
        return self._get(self.invest_signer_path(invest_id))

    def store_invest_signer(self, invest_id: int, secret: str) -> None:
        self._put(self.invest_signer_path(invest_id), secret)

    def ensure_invest_signer(self, invest_id: int, factory: Callable[[], str]) -> Tuple[str, bool]:
        """Return `(secret, created)` for the invest signer, creating it once.

        Compare-and-swap, not a blind write: the entry is created only when it
        is absent (`cas=0`). Two concurrent deploys therefore cannot both mint a
        key — the loser of the race adopts the winner's secret, which is the only
        value the contract will ever verify. An existing key is never overwritten:
        replacing it would silently invalidate the on-chain `signer_key`.
        """
        return self._ensure_secret(
            self.invest_signer_path(invest_id), factory, "signer", invest_id
        )

    def get_invest_relayer(self, invest_id: int) -> str:
        """Soroban source account for custodial mints (`user_mint`).

        This account pays the transaction fee, so it also needs XLM.
        """
        return self._get(self.invest_relayer_path(invest_id))

    def store_invest_relayer(self, invest_id: int, secret: str) -> None:
        self._put(self.invest_relayer_path(invest_id), secret)

    def ensure_invest_relayer(self, invest_id: int, factory: Callable[[], str]) -> Tuple[str, bool]:
        """Return `(secret, created)` for the invest treasury key, created once.

        Same compare-and-swap contract as the signer: `cas=0`, so a concurrent
        caller adopts the winner's key instead of racing it, and an existing key
        is never overwritten. Unlike the signer, the relayer is not referenced
        on-chain — no contract stores its address — so creating it lazily is
        safe. Overwriting it is not: the account holds every custodial mint of
        the investment, and a rotation would strand that balance.
        """
        return self._ensure_secret(
            self.invest_relayer_path(invest_id), factory, "relayer", invest_id
        )

    def get_invest_relayer_address(self, invest_id: int) -> str:
        """Public address of the invest treasury, derived from the relayer key.

        `user_mint` credits whoever signs, so this address is where custodial
        mints accumulate. Deriving it keeps the address and the key from ever
        disagreeing, which is exactly the bug the removed `pooled_wallet`
        column used to cause.
        """
        # Imported here so the module stays importable without stellar_sdk,
        # which the seeding scripts do not need.
        from stellar_sdk import Keypair

        return Keypair.from_secret(self.get_invest_relayer(invest_id)).public_key

    # ─── Platform-scoped keys ─────────────────────────────────────────────────

    def get_platform_deploy(self) -> str:
        """Pays the wasm upload and contract creation fees.

        Holds no authority over the deployed contract: `__constructor` writes the
        admin set it receives as an argument, so the deploying account is only a
        payer.
        """
        return self._get(self.platform_deploy_path())

    def store_platform_deploy(self, secret: str) -> None:
        self._put(self.platform_deploy_path(), secret)

    def get_platform_compliance_admin(self) -> str:
        """Admin of the GLOBAL Compliant-ID registry.

        Can suspend users and add trusted issuers, so it is a different level of
        authority from the deploy key and must never share it.
        """
        return self._get(self.platform_compliance_admin_path())

    def store_platform_compliance_admin(self, secret: str) -> None:
        self._put(self.platform_compliance_admin_path(), secret)

    # ─── Internals ────────────────────────────────────────────────────────────

    def _ensure_secret(
        self, secret_path: str, factory: Callable[[], str], kind: str, invest_id: int
    ) -> Tuple[str, bool]:
        """Create-or-adopt a single-field secret; the caller's factory fills it.

        Read first so an existing secret is returned untouched, then write with
        `cas=0` so two racing callers cannot both mint a key. A failed write is
        re-read: if a value appeared, it is the authoritative one and the caller
        adopts it. Anything else is a hard backend error.
        """
        try:
            return self._get(secret_path), False
        except SecretNotFoundError:
            pass

        candidate = factory()
        if not candidate:
            raise ValueError(f"refusing to store an empty {kind} secret")

        try:
            self.client.secrets.kv.v2.create_or_update_secret(
                path=secret_path,
                secret={"value": candidate},
                mount_point=_KV_MOUNT,
                cas=0,
            )
        except (hvac.exceptions.Forbidden, hvac.exceptions.Unauthorized) as exc:
            logging.error("Vault denied creating %s: %s", secret_path, exc)
            raise SecretPermissionError(secret_path, str(exc)) from exc
        except Exception as exc:  # hvac raises bare exceptions
            # Either the write failed or another writer created the entry first.
            # Re-read: if a value is there, it is the authoritative one.
            try:
                return self._get(secret_path), False
            except SecretNotFoundError:
                logging.error("Vault backend error creating %s: %s", secret_path, exc)
                raise SecretBackendError(secret_path, str(exc)) from exc

        logging.info("Created %s for invest %s in Vault", kind, invest_id)
        return candidate, True

    def _get(self, secret_path: str) -> str:
        try:
            response = self.client.secrets.kv.v2.read_secret_version(
                path=secret_path,
                mount_point=_KV_MOUNT,
                raise_on_deleted_version=False,
            )
        except hvac.exceptions.InvalidPath as exc:
            # Not an error: the caller decides whether an absent secret is
            # expected (provisioning) or fatal (signing without a key).
            logging.debug("Secret %s not found in Vault", secret_path)
            raise SecretNotFoundError(secret_path) from exc
        except (hvac.exceptions.Forbidden, hvac.exceptions.Unauthorized) as exc:
            # The token is valid but its policy does not cover this path. This is
            # a misconfiguration, never a reason to try another source.
            logging.error("Vault denied reading %s: %s", secret_path, exc)
            raise SecretPermissionError(secret_path, str(exc)) from exc
        except Exception as exc:
            logging.error("Vault backend error reading %s: %s", secret_path, exc)
            raise SecretBackendError(secret_path, str(exc)) from exc

        value = (response or {}).get("data", {}).get("data", {}).get("value")
        if not value:
            logging.error("Secret %s is present but empty", secret_path)
            raise SecretNotFoundError(secret_path)
        return value

    def _put(self, secret_path: str, value: str) -> None:
        if not value:
            raise ValueError(f"refusing to store an empty value at '{secret_path}'")

        try:
            self.client.secrets.kv.v2.create_or_update_secret(
                path=secret_path,
                secret={"value": value},
                mount_point=_KV_MOUNT,
            )
        except (hvac.exceptions.Forbidden, hvac.exceptions.Unauthorized) as exc:
            logging.error("Vault denied writing %s: %s", secret_path, exc)
            raise SecretPermissionError(secret_path, str(exc)) from exc
        except Exception as exc:
            logging.error("Vault backend error writing %s: %s", secret_path, exc)
            raise SecretBackendError(secret_path, str(exc)) from exc


_client = None
_client_lock = threading.Lock()


def get_vault_client() -> VaultClient:
    """Process-wide singleton: each hvac.Client keeps a session pool."""
    global _client
    with _client_lock:
        if _client is None:
            _client = VaultClient()
        return _client
