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
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .

EXPOSE 8000

# The app reads its configuration from .env through pydantic-settings, but
# environment variables win (see config.py), so the stack is driven from
# docker-compose.yml.
CMD ["uvicorn", "main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--proxy-headers", \
     "--reload", \
     "--reload-exclude", "venv/*", \
     "--reload-exclude", "*.log"]
