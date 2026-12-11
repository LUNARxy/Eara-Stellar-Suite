# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------------------
# Production backend image (OpenSpec `security-hardening`, task 12.2).
#
# This file is deliberately separate from docker/backend.Dockerfile, which stays
# the development image: that one bind-mounts the checkout and runs
# `uvicorn --reload`, so it cannot be the image that runs in production.
#
# Differences from the dev image:
#   - base images are pinned by digest (`tag@sha256:...`), not by mutable tag;
#   - dependencies are resolved in a builder stage, so the runtime stage has no
#     compilers, headers or package-manager caches;
#   - the process runs as an unprivileged, fixed-uid user (10001);
#   - no `--reload`, no shell-on-import surprises: `ENTRYPOINT`/`CMD` are exec-form;
#   - no `curl`, no `git`, no `build-essential` in the final stage;
#   - runtime configuration is environment-only (there is no `.env` in the image);
#     secrets arrive from Vault, and the Vault token from a mounted secret file.
#
# The compose file that runs it (docker-compose.prod.yml) adds the rest of the
# container constraints: read-only root filesystem, tmpfs for /tmp, all
# capabilities dropped, no-new-privileges, CPU/RAM limits and no code mounts.
#
# Digests resolved with `docker inspect --format '{{index .RepoDigests 0}}'`
# on 2026-12-02. Re-pin deliberately (and re-run the verification script), never
# by bumping the tag alone.
# ---------------------------------------------------------------------------
ARG PYTHON_IMAGE=python:3.10-slim@sha256:6ff506466f8b1e981719b468cc0023b8ef000b983cdec0eafe119d01f379e31d
ARG RUST_IMAGE=rust:1.92-slim@sha256:bf3368a992915f128293ac76917ab6e561e4dda883273c8f5c9f6f8ea37a378e
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb

# ---------------------------------------------------------------------------
# Stage 1: build the LunarXY contract wasm. Same invocation as the dev image:
# the backend deploys contract instances on demand, so the wasm ships in the
# image and deployment never depends on a binary on the operator's machine.
# ---------------------------------------------------------------------------
FROM ${RUST_IMAGE} AS contract-build

RUN apt-get update && apt-get install -y --no-install-recommends \
        pkg-config \
        libssl-dev \
        git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /contracts

COPY stellar_contracts/rust-toolchain.toml ./
RUN rustup toolchain install --profile minimal \
    && rustup target add wasm32v1-none

COPY stellar_contracts/Cargo.toml stellar_contracts/Cargo.lock ./
COPY stellar_contracts/contracts ./contracts

RUN cargo rustc \
        --manifest-path=contracts/lunarxy-token/Cargo.toml \
        --crate-type=cdylib \
        --target=wasm32v1-none \
        --release

# ---------------------------------------------------------------------------
# Stage 2: resolve and install the locked dependency graph into a venv.
# Compilers and headers stay in this stage; only /opt/venv is copied forward.
# ---------------------------------------------------------------------------
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS python-deps

ENV PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_NO_CACHE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libgmp-dev \
        libssl-dev \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /bin/

WORKDIR /app
COPY apitokenStellar/pyproject.toml apitokenStellar/uv.lock ./
RUN uv sync --frozen --no-dev

# ---------------------------------------------------------------------------
# Stage 3: runtime. Only the venv, the application sources and the wasm.
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

# Runtime libraries only: libmagic (file type), poppler (KYC PDF rendering),
# pango/cairo/gdk-pixbuf (weasyprint) and libgmp10 (fastecdsa via stellar-sdk).
# `build-essential`, `libgmp-dev`, `curl`, `git` and package lists stay out.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libmagic1 \
        poppler-utils \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz0b \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        shared-mime-info \
        fonts-dejavu-core \
        libgmp10 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:${PATH}" \
    XDG_CACHE_HOME=/tmp/.cache

COPY --from=python-deps /opt/venv /opt/venv

WORKDIR /app

# Explicit allowlist, never `COPY apitokenStellar/ ./`. The build context holds
# .env, log.txt, uploads and the virtualenv; the root .dockerignore is the
# second half of the same control. `alembic/` is here because the migration job
# runs `python -m alembic upgrade head` from this image, and `docker/*.py` is the
# seed/bootstrap package.
COPY apitokenStellar/alembic.ini ./
COPY apitokenStellar/alembic ./alembic
COPY apitokenStellar/api ./api
COPY apitokenStellar/blockchain ./blockchain
COPY apitokenStellar/process ./process
COPY apitokenStellar/vault ./vault
COPY apitokenStellar/config.py apitokenStellar/main.py ./
COPY apitokenStellar/docker/*.py ./docker/
COPY --from=contract-build /contracts/target/wasm32v1-none/release/lunarxy_token.wasm ./contracts/lunarxy_token.wasm
# A second copy outside /app: the development bind mount (./apitokenStellar:/app)
# hides /app/contracts, and the deploy service also looks here.
COPY --from=contract-build /contracts/target/wasm32v1-none/release/lunarxy_token.wasm /opt/eara/lunarxy_token.wasm

# Fixed, unprivileged identity. /app/public and /app/private are the only paths
# the process writes to; both are named volumes in production, and a named volume
# inherits this ownership on first mount. /tmp is a tmpfs (compose), so nothing
# else on the root filesystem has to be writable.
RUN groupadd --gid 10001 eara \
    && useradd --uid 10001 --gid 10001 --no-create-home \
        --home-dir /app --shell /usr/sbin/nologin eara \
    && mkdir -p public private \
    && chown -R 10001:10001 /app

USER 10001:10001

EXPOSE 8000
STOPSIGNAL SIGTERM

# The image has no curl on purpose; the health probe is the interpreter that is
# already there. /docs is served by this app and is what the dev healthcheck
# uses, so the probe exercises the real ASGI stack including startup checks.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/docs', timeout=3)"]

# Exec form: no shell, no `--reload`, no watchfiles. A single worker keeps the
# in-process schedulers and locks single-owner; scale with replicas, not workers.
# `--no-access-log`: uvicorn's access line includes the query string. The
# application's allowlisted JSON access log (`eara.request` in main.py) is the
# only request log this image emits.
CMD ["uvicorn", "main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--proxy-headers", \
     "--no-access-log", \
     "--no-server-header"]
