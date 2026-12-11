# ---------------------------------------------------------------------------
# Stage 1: build the LunarXY contract wasm.
#
# The backend deploys contract instances on demand, so it needs the wasm at
# runtime. `stellar contract build` only wraps this exact `cargo rustc`
# invocation, so the Stellar CLI is not required here: rustup + the pinned
# toolchain + the wasm32v1-none target is enough and keeps the layer small.
# ---------------------------------------------------------------------------
FROM rust:1.92-slim AS contract-build

RUN apt-get update && apt-get install -y --no-install-recommends \
        pkg-config \
        libssl-dev \
        git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /contracts

# The toolchain channel is pinned in this file, so copy it first: rustup then
# downloads exactly that nightly.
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
# Stage 2: runtime image.
# ---------------------------------------------------------------------------
FROM python:3.10-slim

# Runtime libraries required by the pinned Python dependencies:
#   libmagic1        -> python-magic (api/v1/base/base_files.py)
#   poppler-utils    -> pdf2image / pdftoppm (KYC PDF rendering)
#   pango/cairo/...  -> weasyprint (PDF generation)
#   libgmp           -> fastecdsa (transitive dep of stellar-sdk)
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/usr/local

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libgmp-dev \
        libmagic1 \
        poppler-utils \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz0b \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        shared-mime-info \
        fonts-dejavu-core \
        curl \
    && rm -rf /var/lib/apt/lists/*

# uv resolves and installs the locked dependency graph far faster than pip.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Copy only the manifests first so the dependency layer is cached independently
# of source changes. --no-dev keeps the test and audit tooling out of the image.
COPY apitokenStellar/pyproject.toml apitokenStellar/uv.lock ./
RUN uv sync --frozen --no-dev

# Explicit allowlist, not `COPY apitokenStellar/ ./`. The build context also
# holds .env, log.txt, uploaded documents, the virtualenv and the Vault files;
# copying the directory wholesale shipped all of them into the image. Every path
# the runtime needs is listed here, and the root .dockerignore keeps the rest out
# of the context in the first place. Adding a runtime module means adding it
# here: apitokenStellar/tests/test_image_hygiene.py fails otherwise.
#
# `alembic/` and alembic.ini are here because the `api-migrate` job runs
# `python -m alembic upgrade head` from this same image. `docker/*.py` is the
# seed/bootstrap package, not the Dockerfiles next to it.
COPY apitokenStellar/alembic.ini ./
COPY apitokenStellar/alembic ./alembic
COPY apitokenStellar/api ./api
COPY apitokenStellar/blockchain ./blockchain
COPY apitokenStellar/process ./process
COPY apitokenStellar/vault ./vault
COPY apitokenStellar/config.py apitokenStellar/main.py ./
COPY apitokenStellar/gunicorn.conf.py ./
COPY apitokenStellar/docker/*.py ./docker/

# Upload directories are runtime storage, not build output: create them empty so
# the app's relative `public/...` and `private/...` writes work, and let the
# operator mount a volume (or the dev bind mount) over them. No uploaded file or
# index stub is baked in.
RUN mkdir -p public private

# The deploy service looks for the wasm next to the code (see
# blockchain/stellar/stellar_deploy.py). Compiling it in the image means a
# deployment never depends on a binary sitting on the operator's machine.
COPY --from=contract-build /contracts/target/wasm32v1-none/release/lunarxy_token.wasm ./contracts/lunarxy_token.wasm
# A second copy outside /app: the development bind mount (./apitokenStellar:/app)
# hides /app/contracts, and the deploy service also looks here.
COPY --from=contract-build /contracts/target/wasm32v1-none/release/lunarxy_token.wasm /opt/eara/lunarxy_token.wasm

EXPOSE 8000

# The image carries no .env: pydantic-settings reads the environment here (an
# .env file would still be honoured outside the image, see config.py), so every
# value is supplied by docker-compose.yml or the orchestrator. See
# docs/environments.md for the full variable list.
# `--no-access-log`: uvicorn's access line includes the query string. The
# application's allowlisted JSON access log (`eara.request` in main.py) is the
# only request log this image emits.
CMD ["uvicorn", "main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--proxy-headers", \
     "--no-access-log", \
     "--reload", \
     "--reload-exclude", "venv/*", \
     "--reload-exclude", "*.log"]
