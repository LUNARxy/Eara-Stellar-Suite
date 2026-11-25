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

Secret naming is path-based, one KV v2 entry per key:

    secret/data/eara/invests/{invest_id}/signer    # Ed25519 that signs user_mint
    secret/data/eara/invests/{invest_id}/relayer   # Soroban tx sender for custodial mints
    secret/data/eara/platform/deploy               # pays contract deploy fees
    secret/data/eara/platform/compliance-admin     # admin of the global Compliant-ID registry

The value stored under each path is a single field, `value`, holding either a
Stellar Strkey seed (`S...`) or, for the global keys, whatever the caller
supplies.
"""

import logging
import os
import threading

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
        token = config.HVAC_TOKEN or os.environ.get("VAULT_TOKEN", "")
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
                "auth", "neither HVAC_TOKEN nor HVAC_USER/HVAC_PASSWORD is configured"
            )

        return client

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

    def get_invest_relayer(self, invest_id: int) -> str:
        """Soroban source account for custodial mints (`user_mint`).

        This account pays the transaction fee, so it also needs XLM.
        """
        return self._get(self.invest_relayer_path(invest_id))

    def store_invest_relayer(self, invest_id: int, secret: str) -> None:
        self._put(self.invest_relayer_path(invest_id), secret)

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
