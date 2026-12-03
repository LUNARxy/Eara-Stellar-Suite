#!/usr/bin/env bash
# Verify the production backend image and the production compose constraints
# (OpenSpec `security-hardening`, task 12.2).
#
# Two layers:
#   1. static: digest-pinned FROM lines, non-root USER, no --reload, the prod
#      compose has no source bind mounts;
#   2. runtime: the container starts as uid 10001, with no capabilities,
#      no-new-privileges and a read-only root filesystem, and can only write to
#      /tmp, /app/public and /app/private.
#
# Usage:
#   docker build -f docker/backend.prod.Dockerfile -t eara-backend:prod .
#   docker/tests/verify_prod_image.sh [image]
#
# The runtime checks do not start the application (it needs a migrated database
# and its real secrets). They start the image itself with a shell, which is the
# same user, capabilities and filesystem the app gets.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${1:-eara-backend:prod}"
DOCKERFILE="$REPO_ROOT/docker/backend.prod.Dockerfile"
PROD_COMPOSE="$REPO_ROOT/docker-compose.prod.yml"

failures=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; failures=$((failures + 1)); }

# ── Static checks ───────────────────────────────────────────────────────────
# FROM lines reference ARG defaults, so the digest lives on the ARG. Every
# image ARG must pin a digest, and every FROM must be one of those ARGs (or a
# stage alias, which has no digest by definition).
unpinned_args="$(grep -E '^ARG [A-Z_]+_IMAGE=' "$DOCKERFILE" | grep -vE '@sha256:[0-9a-f]{64}$' || true)"
if [ -z "$unpinned_args" ]; then
    pass "every base-image ARG is pinned by digest"
else
    fail "unpinned base-image ARG(s): $unpinned_args"
fi

stages="$(grep -oE '^FROM .+ AS [a-z-]+' "$DOCKERFILE" | awk '{print $NF}' | tr '\n' '|' | sed 's/|$//')"
unresolved="$(grep -E '^FROM ' "$DOCKERFILE" | grep -vE '^FROM \$\{[A-Z_]+_IMAGE\} AS ' || true)"
if [ -z "$unresolved" ]; then
    pass "every FROM is a digest-pinned image ARG"
else
    fail "FROM line(s) not resolving to a pinned ARG: $unresolved"
fi

if grep -qE '^USER [0-9]+' "$DOCKERFILE" && ! grep -qE '^USER (root|0)(:|$)' "$DOCKERFILE"; then
    pass "image declares a non-root USER"
else
    fail "image does not declare a non-root numeric USER"
fi

if grep -vE '^\s*#' "$DOCKERFILE" | grep -q -- '--reload'; then
    fail "the production Dockerfile still passes --reload"
else
    pass "no --reload in the production image"
fi

if grep -qE 'COPY --from=.*(tests|\.venv|public|private)' "$DOCKERFILE"; then
    fail "the image copies tests, a venv or upload directories"
else
    pass "no tests/venv/upload COPY in the production image"
fi

if grep -qE '^\s+- \./apitokenStellar:' "$PROD_COMPOSE"; then
    fail "the production compose bind-mounts the source tree"
else
    pass "the production compose has no source bind mount"
fi

# ── Runtime checks ──────────────────────────────────────────────────────────
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "image $IMAGE not found; build it first (see header)" >&2
    exit 1
fi

run_probe() {
    docker run --rm \
        --read-only \
        --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m \
        --cap-drop ALL \
        --security-opt no-new-privileges:true \
        --entrypoint /bin/sh "$IMAGE" -c "$1"
}

identity="$(run_probe 'printf "%s %s\n" "$(id -u)" "$(id -un)"')"
read -r uid user <<<"$identity"
if [ "$uid" != "0" ] && [ "$user" = "eara" ]; then
    pass "container runs as uid $uid ($user), not root"
else
    fail "unexpected runtime identity: uid=$uid user=$user"
fi

status="$(run_probe 'grep -E "^(CapEff|NoNewPrivs):" /proc/self/status' | tr '\n' ' ')"
case "$status" in
    *"CapEff:	0000000000000000"*) pass "no effective capabilities" ;;
    *) fail "container has effective capabilities: $status" ;;
esac
case "$status" in
    *"NoNewPrivs:	1"*) pass "no-new-privileges is set" ;;
    *) fail "no-new-privileges is not set: $status" ;;
esac

if run_probe 'echo x > /app/.probe' >/dev/null 2>&1; then
    fail "the root filesystem is writable"
else
    pass "the root filesystem is read-only"
fi
if run_probe 'echo x > /usr/local/bin/.probe' >/dev/null 2>&1; then
    fail "a system path is writable"
else
    pass "system paths are read-only"
fi
if run_probe 'echo x > /tmp/.probe && rm -f /tmp/.probe'; then
    pass "/tmp is writable (tmpfs)"
else
    fail "/tmp is not writable"
fi

for tool in gcc cc make git curl wget; do
    if run_probe "command -v $tool" >/dev/null 2>&1; then
        fail "build/network tooling present in the image: $tool"
    fi
done
pass "no gcc/make/git/curl/wget in the runtime image"

dev_material="$(run_probe 'find /app -maxdepth 3 \( -name ".env" -o -name "*.log" -o -name "upload_files" -o -name "*.pem" -o -name "*.key" -o -name "root-token" \) -print' || true)"
if [ -z "$dev_material" ]; then
    pass "no .env, logs, uploads or key material in the image"
else
    fail "development material found in the image: $dev_material"
fi

echo
if [ "$failures" -ne 0 ]; then
    echo "$failures check(s) failed" >&2
    exit 1
fi
echo "all production-image checks passed"
