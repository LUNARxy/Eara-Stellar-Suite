"""Vault Transit wrapper used to protect KYC documents (task 11.5).

Unlike `vault_client.py`, which stores Stellar signing keys in KV v2, this module
talks to the Transit secrets engine: Vault never returns the key material, it
only wraps and unwraps it. Two operations are used:

* `generate_data_key` — mints a fresh AES-256 key and returns it twice: in
  plaintext (for the local AES-GCM envelope) and wrapped by the named Transit
  key (stored next to the ciphertext). This is the standard envelope pattern;
  the wrapped copy is what makes the file recoverable later.
* `decrypt_data` — unwraps that data key when the file is read.

Every failure is `TransitUnavailable`. There is deliberately no local-key
fallback and no "encrypt with a constant" path: a document that cannot be
protected is not stored at all, and one that cannot be unwrapped is not served.

The Transit engine and the named key are provisioned by `docker/vault/entrypoint.sh`
in the local stack. `ensure_key()` covers a key that is missing on an already
initialised engine (idempotent create, never an overwrite) so a fresh deployment
does not need a shell step, but it does not enable the engine itself: that is an
operator action, and the app token in a real deployment must not have `sys`
capabilities.
"""

from __future__ import annotations

import base64
import logging
from typing import Optional

import hvac

import config
from vault.vault_client import SecretBackendError, get_vault_client

LOGGER = logging.getLogger("eara.vault.transit")

# aes256-gcm96 is the default and produces a 32-byte data key.
DATA_KEY_BYTES = 32


class TransitUnavailable(Exception):
    """Vault Transit is unreachable, sealed, denied, or the key is missing.

    Callers must treat this as a hard failure: no plaintext fallback, no
    unauthenticated download, no "store it anyway".
    """

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(f"Vault Transit unavailable: {detail}")


class TransitClient:
    def __init__(
        self,
        *,
        client: Optional[hvac.Client] = None,
        mount_point: Optional[str] = None,
        key_name: Optional[str] = None,
    ):
        self._client = client
        self.mount_point = mount_point or config.settings.KYC_TRANSIT_MOUNT
        self.key_name = key_name or config.settings.KYC_TRANSIT_KEY_NAME
        self._key_checked = False

    # ─── Plumbing ─────────────────────────────────────────────────────────────

    @property
    def client(self) -> hvac.Client:
        if self._client is None:
            try:
                self._client = get_vault_client().client
            except SecretBackendError as exc:
                raise TransitUnavailable(str(exc)) from exc
        return self._client

    def _run(self, description: str, call):
        try:
            return call()
        except hvac.exceptions.InvalidPath as exc:
            raise TransitUnavailable(f"{description}: key or mount not found") from exc
        except Exception as exc:  # hvac raises bare exceptions
            LOGGER.error("Transit %s failed: %s", description, exc)
            raise TransitUnavailable(f"{description}: {exc}") from exc

    # ─── Key lifecycle ────────────────────────────────────────────────────────

    def ensure_key(self) -> None:
        """Create the Transit key once if it is absent; never rotate or overwrite.

        Idempotent by design: creating an existing key in Transit returns the
        existing one, and rotation is an explicit operator operation with its own
        versioning semantics.
        """
        if self._key_checked:
            return

        def _read():
            return self.client.secrets.transit.read_key(
                name=self.key_name, mount_point=self.mount_point
            )

        try:
            self._run("read_key", _read)
        except TransitUnavailable as read_error:
            # A missing key is the only case where creating one is safe. An
            # unreachable Vault or a denied token must stay fatal.
            if "not found" not in str(read_error):
                raise
            self._run(
                "create_key",
                lambda: self.client.secrets.transit.create_key(
                    name=self.key_name, mount_point=self.mount_point
                ),
            )
            LOGGER.info("Created Transit key %s", self.key_name)

        self._key_checked = True

    # ─── Envelope operations ──────────────────────────────────────────────────

    def generate_data_key(self) -> tuple[bytes, str]:
        """Return `(plaintext_key, wrapped_key)` for one document."""
        self.ensure_key()

        def _generate():
            return self.client.secrets.transit.generate_data_key(
                name=self.key_name,
                key_type="plaintext",
                mount_point=self.mount_point,
            )

        response = self._run("generate_data_key", _generate)
        data = (response or {}).get("data", {})
        plaintext_b64 = data.get("plaintext")
        wrapped = data.get("ciphertext")
        if not plaintext_b64 or not wrapped:
            raise TransitUnavailable("generate_data_key returned no key material")

        try:
            plaintext = base64.b64decode(plaintext_b64)
        except Exception as exc:  # pragma: no cover - defensive
            raise TransitUnavailable("generate_data_key returned invalid base64") from exc

        if len(plaintext) != DATA_KEY_BYTES:
            raise TransitUnavailable(
                f"expected a {DATA_KEY_BYTES}-byte data key, got {len(plaintext)}"
            )
        return plaintext, str(wrapped)

    def decrypt_data_key(self, wrapped: str) -> bytes:
        self.ensure_key()

        def _decrypt():
            return self.client.secrets.transit.decrypt_data(
                name=self.key_name,
                ciphertext=wrapped,
                mount_point=self.mount_point,
            )

        response = self._run("decrypt_data", _decrypt)
        plaintext_b64 = ((response or {}).get("data", {}) or {}).get("plaintext")
        if not plaintext_b64:
            raise TransitUnavailable("decrypt_data returned no key material")

        try:
            plaintext = base64.b64decode(plaintext_b64)
        except Exception as exc:  # pragma: no cover - defensive
            raise TransitUnavailable("decrypt_data returned invalid base64") from exc

        if len(plaintext) != DATA_KEY_BYTES:
            raise TransitUnavailable(
                f"expected a {DATA_KEY_BYTES}-byte data key, got {len(plaintext)}"
            )
        return plaintext


_client: Optional[TransitClient] = None


def get_transit_client() -> TransitClient:
    global _client
    if _client is None:
        _client = TransitClient()
    return _client


def reset_transit_client() -> None:
    """Drop the cached client (tests and key rotation in a long-lived process)."""
    global _client
    _client = None
