from typing import Any, Dict, List, Optional, Union
from urllib.parse import urlparse

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Cross-origin access for local development only. The two Vue apps are served
# from these ports by `vue.config.js` (admin 8081, investor 8082) and 8080 is
# the documented default. An explicit list is required in every other
# environment; see `CORS_ALLOWED_ORIGINS` below.
DEVELOPMENT_CORS_ORIGINS = [
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://localhost:8081",
    "http://127.0.0.1:8081",
    "http://localhost:8082",
    "http://127.0.0.1:8082",
]

# Single source of truth for every network-dependent value (OpenSpec 12.3).
#
# `STELLAR_NETWORK` selects one row; endpoints, passphrase, the Compliance
# registry and the native Stellar Asset Contract are derived from that row. Do
# not add a second, independent setting for any of these values: the previous
# defaults mixed mainnet Horizon with a testnet RPC endpoint, which produced
# signatures that failed on-chain with no clear error.
#
# Contract addresses are part of the table on purpose. The global registry is
# deployed per network, so it is a property of the network, not a free-form
# override. `None` means the selector has no value for that network: `mainnet`
# requires an explicit registry at startup, and `futurenet` fails closed at the
# operation that needs it instead of silently writing to another chain's
# registry.
#
# `mainnet` is the one row with no defaults for the Soroban RPC and the
# registry. SDF runs no public mainnet Soroban RPC, and a community endpoint is
# not an acceptable silent default for real money, so both values must come
# from `STELLAR_RPC_URL` and `COMPLIANT_ID_CONTRACT_ID` (D-08). The selector
# refuses to start on mainnet when either is missing or does not belong to
# mainnet; there is no fallback to testnet values or to a third-party endpoint.
STELLAR_NETWORKS: Dict[str, Dict[str, Any]] = {
    "testnet": {
        "horizon_url": "https://horizon-testnet.stellar.org",
        "rpc_url": "https://soroban-testnet.stellar.org",
        "network_passphrase": "Test SDF Network ; September 2015",
        "compliant_id_contract_id": (
            "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
        ),
    },
    "mainnet": {
        "horizon_url": "https://horizon.stellar.org",
        # Deliberately no default: the operator must name the RPC they chose
        # and verified, and the registry deployed for mainnet.
        "rpc_url": None,
        "network_passphrase": "Public Global Stellar Network ; September 2015",
        "compliant_id_contract_id": None,
    },
    "futurenet": {
        "horizon_url": "https://horizon-futurenet.stellar.org",
        "rpc_url": "https://rpc-futurenet.stellar.org",
        "network_passphrase": "Test SDF Future Network ; October 2022",
        "compliant_id_contract_id": None,
    },
}

# Development keeps a safe default so a checkout starts without extra setup.
# Production must name its network explicitly; the validator below enforces it.
DEFAULT_STELLAR_NETWORK = "testnet"


def _clean_setting(value: Any) -> Optional[str]:
    """Normalise an optional string setting; blank counts as absent."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _is_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _is_contract_address(value: str) -> bool:
    from stellar_sdk import StrKey

    return StrKey.is_valid_contract(value)


def _native_sac_contract_id(passphrase: str) -> str:
    """Address of the native XLM Stellar Asset Contract for a network.

    Derived from the passphrase because the native asset has no configured
    address; `native` in the database is only a marker. Keeping the derivation
    here means the selector, the signing path and the SAC cannot disagree.
    """
    from stellar_sdk import Asset

    return Asset.native().contract_id(passphrase)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # A startup validation error would otherwise echo the whole environment,
        # including JWT_SECRET_KEY and any credential inside ANTIVIRUS_COMMAND.
        hide_input_in_errors=True,
    )

    ENVIRONMENT: str = "development"
    IS_DEVELOPMENT_ENVIROMENT: bool = True
    DEV_EMAILS: List[str] = [""]

    SQLALCHEMY_DATABASE_URL: str

    HVAC_URL: str = "http://localhost:8200"
    HVAC_USER: str = "api"
    HVAC_PASSWORD: str = ""
    # Token auth for the local dev stack. In a real deployment use userpass
    # (HVAC_USER/HVAC_PASSWORD) and leave this empty.
    HVAC_TOKEN: str = ""

    SLUG_PORJECT_RESIGN: str = ""

    # --- Stellar network selector (OpenSpec 12.3) ----------------------------
    # `STELLAR_NETWORK` is the only network input. The four variables below
    # predate it: on a network whose table row has a value they must agree with
    # it and are never the effective value; on `mainnet`, whose row has no RPC
    # or registry, they are the required input (D-08).
    STELLAR_NETWORK: Optional[str] = None
    STELLAR_HORIZON_URL: Optional[str] = None
    STELLAR_RPC_URL: Optional[str] = None
    STELLAR_NETWORK_PASSPHRASE: Optional[str] = None
    COMPLIANT_ID_CONTRACT_ID: Optional[str] = None
    # Derived from the selector at startup; never configure it directly.
    STELLAR_NATIVE_SAC_CONTRACT_ID: str = ""

    # The Stellar signing keys are NOT environment variables: they live in Vault
    # (see vault/vault_client.py). Keeping them here as well would mean two
    # sources of truth for the same secret.

    JWT_SECRET_KEY: str

    # --- Session transport (OpenSpec `session-security`, tasks 8.1-8.4) -------
    # Access tokens are short-lived and stay in client memory; the refresh
    # token rotates on every use and travels only in an HttpOnly cookie.
    AUTH_ACCESS_TOKEN_EXPIRE_MINUTES: int = 10
    AUTH_REFRESH_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7
    AUTH_REFRESH_COOKIE_NAME: str = "eara_refresh"
    AUTH_CSRF_COOKIE_NAME: str = "eara_csrf"
    AUTH_COOKIE_PATH: str = "/v1/public/login"
    AUTH_COOKIE_DOMAIN: Optional[str] = None
    # None keeps the Secure flag on outside development, where the stack is
    # served over plain http. Set it explicitly to override either way.
    AUTH_COOKIE_SECURE: Optional[bool] = None
    AUTH_COOKIE_SAMESITE: str = "lax"

    # Exact per-environment origin allowlist. Empty means "no cross-origin
    # access", which is the only safe default outside development.
    CORS_ALLOWED_ORIGINS: List[str] = []

    # --- Authentication throttling and password reset (task 8.5) -------------
    # The budgets below are enforced by api/v1/services/rate_limit.py. The
    # store is Redis when RATE_LIMIT_REDIS_URL is set (mandatory in production,
    # D-02) and the in-process table otherwise (one process, development and
    # tests). The proxy limit in docker/proxy/nginx.conf remains the
    # independent second layer. See docs/rate-limits.md.
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 900
    AUTH_LOGIN_ACCOUNT_FAILURES: int = 5
    AUTH_LOGIN_IP_FAILURES: int = 20
    AUTH_BACKOFF_BASE_SECONDS: int = 30
    AUTH_BACKOFF_MAX_SECONDS: int = 900
    AUTH_REGISTER_ATTEMPTS: int = 10
    AUTH_RESET_REQUEST_ACCOUNT_ATTEMPTS: int = 5
    AUTH_RESET_REQUEST_IP_ATTEMPTS: int = 20
    AUTH_RESET_CONFIRM_IP_ATTEMPTS: int = 20
    AUTH_KYC_SUBMISSION_ATTEMPTS: int = 20
    AUTH_RESET_TOKEN_TTL_MINUTES: int = 15

    # --- Shared throttling store (D-02) --------------------------------------
    # Empty means the in-process limiter, correct only for a single process.
    # Production requires a URL: several workers or replicas must share one
    # budget, and that refusal to start is what makes the limit real.
    # `rediss://` is accepted for a TLS store. The URL carries a password, so
    # it is never logged and startup errors never echo it.
    RATE_LIMIT_REDIS_URL: str = ""
    RATE_LIMIT_REDIS_KEY_PREFIX: str = "eara:rl:"
    # Seconds per Redis socket operation. A slow store must fail the request,
    # not hold it: timeouts surface as 503 (fail closed).
    RATE_LIMIT_REDIS_TIMEOUT_SECONDS: float = 1.0
    # Development/test only: when Redis is configured but unreachable, use the
    # process counters instead of answering 503. Rejected in production,
    # because a per-process budget is not a shared one.
    RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS: bool = False

    LOCK_FILE: str = ""
    LOCK_FILE_KYC: str = ""

    # --- Upload admission and PDF bounds (task 11.4) -------------------------
    # `MAX_UPLOAD_BYTES` mirrors `client_max_body_size` in the edge proxy: the
    # proxy is the outer wall, the application answers JSON `413` just below it.
    # If you change one, change both (see docs/uploads.md).
    MAX_UPLOAD_BYTES: int = 10 * 1024 * 1024
    # Pillow decode bound for images, checked from the header before decoding.
    UPLOAD_IMAGE_MAX_PIXELS: int = 40_000_000
    # PDF bounds. Page/pixel/side/ratio are measured by `pdfinfo` in an isolated
    # worker; the timeout bounds the worker itself. See services/pdf_inspector.py.
    UPLOAD_PDF_MAX_PAGES: int = 50
    UPLOAD_PDF_MAX_PIXELS: int = 120_000_000
    UPLOAD_PDF_MAX_PAGE_SIDE_POINTS: int = 14_400
    UPLOAD_PDF_MAX_EXPANSION_RATIO: float = 100_000.0
    UPLOAD_PDF_RENDER_DPI: int = 200
    UPLOAD_PDF_TIMEOUT_SECONDS: float = 15.0
    UPLOAD_PDF_WORKER_MEMORY_BYTES: int = 512 * 1024 * 1024
    # Worker slots and how long an upload waits for one before being refused.
    UPLOAD_PDF_CONCURRENCY: int = 2
    UPLOAD_PDF_QUEUE_TIMEOUT_SECONDS: float = 5.0

    # --- Antivirus hook (task 11.6) ------------------------------------------
    # Empty command means "no scanner configured". `ANTIVIRUS_REQUIRED` turns a
    # missing or broken scanner into a refused upload instead of an unscanned
    # one. In production both are mandatory: `require_antivirus_in_production`
    # below refuses to start when the flag is false or the command is empty.
    # Development and test keep the optional hook. See docs/uploads.md.
    ANTIVIRUS_COMMAND: str = ""
    ANTIVIRUS_REQUIRED: bool = False
    ANTIVIRUS_TIMEOUT_SECONDS: float = 60.0

    # --- KYC document protection (task 11.5) ---------------------------------
    # KYC files are envelope-encrypted with a Vault Transit data key and stored
    # under their own root, never under `public/`. The root is mounted as a
    # separate volume in docker-compose and is created with mode 0700.
    # `KYC_TRANSIT_KEY_NAME` is the Transit key the data keys are wrapped with;
    # the app refuses to operate when Vault cannot answer (fail closed).
    KYC_STORAGE_ROOT: str = "private/kyc"
    KYC_TRANSIT_MOUNT: str = "transit"
    KYC_TRANSIT_KEY_NAME: str = "eara-kyc-documents"
    # Signed download URLs: short-lived by contract. The ceiling is enforced so
    # a misconfiguration cannot mint a long-lived link.
    KYC_SIGNED_URL_TTL_SECONDS: int = 300
    # Retention window for a KYC file. Purged by `services.kyc_retention`.
    KYC_RETENTION_DAYS: int = 1825

    # --- Supporting document protection (payment proofs, users_documents_others)
    # These documents are envelope-encrypted like KYC files but under their own
    # root and with their own domain-separated download signature. The Transit
    # key defaults to the KYC key because it is the only one the API token is
    # provisioned to use: `api.hcl` grants read on `transit/keys/*` but not
    # create, so pointing this at a new key name needs an operator to create it
    # first. See docs/data-handling.md.
    DOCUMENT_STORAGE_ROOT: str = "private/documents"
    DOCUMENT_TRANSIT_KEY_NAME: str = "eara-kyc-documents"
    DOCUMENT_SIGNED_URL_TTL_SECONDS: int = 300

    AWS_ENDPOINT_URL: str = (
        "http://localhost:4566" if IS_DEVELOPMENT_ENVIROMENT else None
    )
    AWS_REGION_NAME: str = "us-east-1"

    # --- Forwarded client address (OpenSpec `security-hardening`, H-2) --------
    # Uvicorn reads this from the environment itself when it runs with
    # `--proxy-headers` (the image CMD does). It must name the edge proxy's
    # address or CIDR, because `X-Forwarded-For` is client-controlled: with a
    # wildcard, anyone can claim any IP and every per-IP throttle becomes
    # spoofable (docs/rate-limits.md). Compose requires it in production
    # (`${FORWARDED_ALLOW_IPS:?}`); this field only exists so a production
    # process can refuse the wildcard even outside compose.
    FORWARDED_ALLOW_IPS: str = ""

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def normalize_environment(cls, v):
        value = str(v or "development").strip().lower()
        if value not in {"development", "test", "production"}:
            raise ValueError(
                "ENVIRONMENT must be one of development, test or production"
            )
        return value

    @model_validator(mode="after")
    def resolve_stellar_network(self):
        """Derive every network-dependent value from `STELLAR_NETWORK`.

        The legacy variables are validated so a configuration that names one
        network but carries another network's endpoint, passphrase or contract
        fails loudly at startup instead of producing invalid signatures. The
        effective values always come from the table, never from the overrides,
        with one exception: `mainnet` defines no RPC or registry (D-08), so
        both must be supplied explicitly and are rejected when they belong to
        another network.
        """
        name = str(self.STELLAR_NETWORK or "").strip().lower()
        if not name:
            if self.ENVIRONMENT == "production":
                raise ValueError(
                    "STELLAR_NETWORK must be set explicitly in production"
                )
            name = DEFAULT_STELLAR_NETWORK
        if name not in STELLAR_NETWORKS:
            raise ValueError(
                "STELLAR_NETWORK must be one of "
                + ", ".join(sorted(STELLAR_NETWORKS))
            )

        row = STELLAR_NETWORKS[name]
        provided = {
            "STELLAR_HORIZON_URL": _clean_setting(self.STELLAR_HORIZON_URL),
            "STELLAR_RPC_URL": _clean_setting(self.STELLAR_RPC_URL),
            "STELLAR_NETWORK_PASSPHRASE": _clean_setting(
                self.STELLAR_NETWORK_PASSPHRASE
            ),
            "COMPLIANT_ID_CONTRACT_ID": _clean_setting(
                self.COMPLIANT_ID_CONTRACT_ID
            ),
        }
        problems: List[str] = []

        for field_name, expected in (
            ("STELLAR_HORIZON_URL", row["horizon_url"]),
            ("STELLAR_RPC_URL", row["rpc_url"]),
            ("STELLAR_NETWORK_PASSPHRASE", row["network_passphrase"]),
            ("COMPLIANT_ID_CONTRACT_ID", row["compliant_id_contract_id"]),
        ):
            value = provided[field_name]
            if value is None:
                continue
            if expected is None:
                # mainnet is the only row that accepts an explicit value where
                # the table has none; its checks follow below.
                if name != "mainnet":
                    problems.append(
                        f"{field_name} cannot be set when STELLAR_NETWORK={name}: "
                        "the selector defines no value for it on that network"
                    )
                continue
            if value != expected:
                problems.append(
                    f"{field_name} conflicts with STELLAR_NETWORK={name}; "
                    "derive it from the selector instead of setting it"
                )

        if name == "mainnet":
            rpc_url = provided["STELLAR_RPC_URL"]
            registry = provided["COMPLIANT_ID_CONTRACT_ID"]

            if rpc_url is None:
                problems.append(
                    "STELLAR_RPC_URL is required when STELLAR_NETWORK=mainnet: "
                    "no public Soroban RPC is configured by default. Set it to "
                    "the mainnet RPC endpoint you have chosen and verified."
                )
            elif not _is_http_url(rpc_url):
                problems.append(
                    "STELLAR_RPC_URL must be an http:// or https:// URL when "
                    "STELLAR_NETWORK=mainnet"
                )
            else:
                for other_name, other_row in STELLAR_NETWORKS.items():
                    if other_name != name and other_row["rpc_url"] == rpc_url:
                        problems.append(
                            f"STELLAR_RPC_URL is the {other_name} Soroban RPC "
                            "endpoint; mainnet needs its own RPC"
                        )
                        break

            if registry is None:
                problems.append(
                    "COMPLIANT_ID_CONTRACT_ID is required when "
                    "STELLAR_NETWORK=mainnet: deploy the Compliant-ID registry "
                    "on mainnet and set its C... address. The backend does not "
                    "start on mainnet without a registry."
                )
            elif not _is_contract_address(registry):
                problems.append(
                    "COMPLIANT_ID_CONTRACT_ID must be a Soroban contract "
                    f"address (C..., 56 characters), not {registry!r}"
                )
            else:
                for other_name, other_row in STELLAR_NETWORKS.items():
                    if (
                        other_name != name
                        and other_row["compliant_id_contract_id"] == registry
                    ):
                        problems.append(
                            "COMPLIANT_ID_CONTRACT_ID is the "
                            f"{other_name} registry; deploy a mainnet registry "
                            "and use its own address"
                        )
                        break

        if problems:
            raise ValueError(
                "invalid Stellar network configuration for "
                f"STELLAR_NETWORK={name}: " + " | ".join(problems)
            )

        self.STELLAR_NETWORK = name
        self.STELLAR_HORIZON_URL = row["horizon_url"]
        self.STELLAR_RPC_URL = row["rpc_url"] or provided["STELLAR_RPC_URL"]
        self.STELLAR_NETWORK_PASSPHRASE = row["network_passphrase"]
        self.COMPLIANT_ID_CONTRACT_ID = (
            row["compliant_id_contract_id"]
            or provided["COMPLIANT_ID_CONTRACT_ID"]
            or ""
        )
        self.STELLAR_NATIVE_SAC_CONTRACT_ID = _native_sac_contract_id(
            row["network_passphrase"]
        )
        return self

    @model_validator(mode="after")
    def reject_weak_production_secrets(self):
        if self.ENVIRONMENT != "production":
            return self
        if self.IS_DEVELOPMENT_ENVIROMENT:
            raise ValueError(
                "IS_DEVELOPMENT_ENVIROMENT must be false when ENVIRONMENT=production"
            )

        secret = str(self.JWT_SECRET_KEY or "")
        if len(secret) < 32:
            raise ValueError(
                "JWT_SECRET_KEY is too short for production (minimum 32 characters)"
            )
        lowered = secret.lower()
        for marker in (
            "test",
            "dev",
            "changeme",
            "change-me",
            "password",
            "secret",
            "admin",
            "0123456789abcdef",
        ):
            if marker in lowered:
                raise ValueError(
                    "JWT_SECRET_KEY looks like a development or test secret"
                )

        database_url = str(self.SQLALCHEMY_DATABASE_URL or "")
        for marker in ("eara-app-dev", "eara-migrate-dev", ":root@", "password"):
            if marker in database_url:
                raise ValueError(
                    "SQLALCHEMY_DATABASE_URL uses a development database credential"
                )

        if self.HVAC_TOKEN and "dev" in self.HVAC_TOKEN.lower():
            raise ValueError("HVAC_TOKEN looks like a development token")
        return self

    @model_validator(mode="after")
    def require_antivirus_in_production(self):
        """Scanning is mandatory in production, not an operator policy (D-04).

        The hook in `services/antivirus.py` fails closed only when
        `ANTIVIRUS_REQUIRED` is true, so a production deployment that never set
        it silently stored unscanned uploads. Startup now refuses that
        configuration instead of accepting it. Development and test keep the
        optional hook for a single-developer stack.

        The messages name the variable only: a scanner command line can carry
        credentials and must never be echoed by a startup error.
        """
        if self.ENVIRONMENT != "production":
            return self
        if not bool(self.ANTIVIRUS_REQUIRED):
            raise ValueError(
                "ANTIVIRUS_REQUIRED must be true when ENVIRONMENT=production"
            )
        if not str(self.ANTIVIRUS_COMMAND or "").strip():
            raise ValueError(
                "ANTIVIRUS_COMMAND must be set when ENVIRONMENT=production"
            )
        return self

    @model_validator(mode="after")
    def require_shared_rate_limit_store_in_production(self):
        """D-02: a production limiter without a shared store is not a limit.

        With several workers or replicas an in-process counter multiplies the
        documented budget by the number of processes (and resets on restart),
        so production must name a Redis store. The per-request failure mode is
        `503` from `services/rate_limit.py`; this validator only refuses a
        configuration that could never fail closed correctly. Development and
        test keep the in-process store for a single process.
        """
        if self.ENVIRONMENT != "production":
            return self
        if not str(self.RATE_LIMIT_REDIS_URL or "").strip():
            raise ValueError(
                "RATE_LIMIT_REDIS_URL must be set when ENVIRONMENT=production"
            )
        if self.RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS:
            raise ValueError(
                "RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS must be false "
                "when ENVIRONMENT=production"
            )
        return self

    @field_validator("RATE_LIMIT_REDIS_URL", mode="before")
    @classmethod
    def validate_rate_limit_redis_url(cls, v):
        value = str(v or "").strip()
        if value and not value.startswith(("redis://", "rediss://")):
            raise ValueError(
                "RATE_LIMIT_REDIS_URL must start with redis:// or rediss://"
            )
        return value

    @model_validator(mode="after")
    def reject_wildcard_forwarded_ips(self):
        """H-2: a wildcard `FORWARDED_ALLOW_IPS` trusts every sender.

        Uvicorn rewrites `request.client` from `X-Forwarded-For` for any peer in
        this list. `*` therefore lets a client choose its own address, which
        makes every per-IP throttle keyed on it spoofable and the audit trail
        unreliable. Compose requires the value in production; this refuses the
        one value that is always wrong.
        """
        if self.ENVIRONMENT != "production":
            return self
        entries = [part.strip() for part in str(self.FORWARDED_ALLOW_IPS or "").split(",")]
        if any(entry == "*" for entry in entries):
            raise ValueError(
                "FORWARDED_ALLOW_IPS must name the proxy address or CIDR; '*' is "
                "refused when ENVIRONMENT=production"
            )
        return self

    @field_validator("RATE_LIMIT_REDIS_TIMEOUT_SECONDS")
    @classmethod
    def validate_rate_limit_redis_timeout(cls, v):
        timeout = float(v)
        if timeout <= 0:
            raise ValueError(
                "RATE_LIMIT_REDIS_TIMEOUT_SECONDS must be positive"
            )
        return timeout

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v) -> List[str]:
        if v is None or v == "":
            return []
        if isinstance(v, str):
            import json

            try:
                parsed = json.loads(v)
            except json.JSONDecodeError:
                parsed = [item.strip() for item in v.split(",")]
            v = [parsed] if isinstance(parsed, str) else parsed
        origins: List[str] = []
        for origin in v:
            origin = str(origin).strip().rstrip("/")
            if not origin:
                continue
            if origin == "*":
                raise ValueError(
                    "CORS_ALLOWED_ORIGINS must list explicit origins, not '*'"
                )
            origins.append(origin)
        return origins

    @field_validator("KYC_SIGNED_URL_TTL_SECONDS")
    @classmethod
    def validate_kyc_signed_url_ttl(cls, v):
        ttl = int(v)
        if ttl < 30:
            raise ValueError("KYC_SIGNED_URL_TTL_SECONDS must be at least 30 seconds")
        if ttl > 900:
            raise ValueError("KYC_SIGNED_URL_TTL_SECONDS must not exceed 900 seconds")
        return ttl

    @field_validator("KYC_RETENTION_DAYS")
    @classmethod
    def validate_kyc_retention_days(cls, v):
        days = int(v)
        if days < 1:
            raise ValueError("KYC_RETENTION_DAYS must be at least 1 day")
        return days

    @field_validator("DOCUMENT_SIGNED_URL_TTL_SECONDS")
    @classmethod
    def validate_document_signed_url_ttl(cls, v):
        ttl = int(v)
        if ttl < 30:
            raise ValueError(
                "DOCUMENT_SIGNED_URL_TTL_SECONDS must be at least 30 seconds"
            )
        if ttl > 900:
            raise ValueError(
                "DOCUMENT_SIGNED_URL_TTL_SECONDS must not exceed 900 seconds"
            )
        return ttl

    @field_validator("AUTH_COOKIE_SAMESITE", mode="before")
    @classmethod
    def normalize_samesite(cls, v):
        value = str(v or "lax").strip().lower()
        if value not in {"lax", "strict", "none"}:
            raise ValueError("AUTH_COOKIE_SAMESITE must be lax, strict or none")
        return value

    @model_validator(mode="after")
    def apply_development_defaults(self):
        if not self.CORS_ALLOWED_ORIGINS and self.ENVIRONMENT == "development":
            self.CORS_ALLOWED_ORIGINS = list(DEVELOPMENT_CORS_ORIGINS)
        return self

    @field_validator("DEV_EMAILS", mode="before")
    @classmethod
    def assemble_emails(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            import json

            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return [i.strip() for i in v.split(",")]
        return v


# Se instancia settings. Pydantic-settings intentará leer de variables de entorno y del fichero .env
# Si faltan campos obligatorios (los que no tienen default), lanzará un error al arrancar.
settings = Settings()

# Mantener compatibilidad con el resto del código que importa variables directas de config
ENVIRONMENT = settings.ENVIRONMENT
IS_DEVELOPMENT_ENVIROMENT = settings.IS_DEVELOPMENT_ENVIROMENT
DEV_EMAILS = settings.DEV_EMAILS
SQLALCHEMY_DATABASE_URL = settings.SQLALCHEMY_DATABASE_URL
HVAC_URL = settings.HVAC_URL
HVAC_USER = settings.HVAC_USER
HVAC_PASSWORD = settings.HVAC_PASSWORD
HVAC_TOKEN = settings.HVAC_TOKEN
SLUG_PORJECT_RESIGN = settings.SLUG_PORJECT_RESIGN

STELLAR_NETWORK = settings.STELLAR_NETWORK
STELLAR_HORIZON_URL = settings.STELLAR_HORIZON_URL
STELLAR_RPC_URL = settings.STELLAR_RPC_URL
STELLAR_NETWORK_PASSPHRASE = settings.STELLAR_NETWORK_PASSPHRASE
STELLAR_NATIVE_SAC_CONTRACT_ID = settings.STELLAR_NATIVE_SAC_CONTRACT_ID
COMPLIANT_ID_CONTRACT_ID = settings.COMPLIANT_ID_CONTRACT_ID

JWT_SECRET_KEY = settings.JWT_SECRET_KEY

AUTH_ACCESS_TOKEN_EXPIRE_MINUTES = settings.AUTH_ACCESS_TOKEN_EXPIRE_MINUTES
AUTH_REFRESH_TOKEN_EXPIRE_MINUTES = settings.AUTH_REFRESH_TOKEN_EXPIRE_MINUTES
AUTH_REFRESH_COOKIE_NAME = settings.AUTH_REFRESH_COOKIE_NAME
AUTH_CSRF_COOKIE_NAME = settings.AUTH_CSRF_COOKIE_NAME
AUTH_COOKIE_PATH = settings.AUTH_COOKIE_PATH
AUTH_COOKIE_DOMAIN = settings.AUTH_COOKIE_DOMAIN
AUTH_COOKIE_SECURE = settings.AUTH_COOKIE_SECURE
AUTH_COOKIE_SAMESITE = settings.AUTH_COOKIE_SAMESITE
CORS_ALLOWED_ORIGINS = settings.CORS_ALLOWED_ORIGINS

LOCK_FILE = settings.LOCK_FILE
LOCK_FILE_KYC = settings.LOCK_FILE_KYC

MAX_UPLOAD_BYTES = settings.MAX_UPLOAD_BYTES
UPLOAD_PDF_MAX_PAGES = settings.UPLOAD_PDF_MAX_PAGES
UPLOAD_PDF_TIMEOUT_SECONDS = settings.UPLOAD_PDF_TIMEOUT_SECONDS

ANTIVIRUS_COMMAND = settings.ANTIVIRUS_COMMAND
ANTIVIRUS_REQUIRED = settings.ANTIVIRUS_REQUIRED

EARASTELLAR_PROMOTER = 17

AWS_ENDPOINT_URL = settings.AWS_ENDPOINT_URL
AWS_REGION_NAME = settings.AWS_REGION_NAME
