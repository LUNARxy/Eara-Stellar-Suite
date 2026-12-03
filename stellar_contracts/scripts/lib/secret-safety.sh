#!/usr/bin/env bash
# =============================================================================
# secret-safety.sh — shared conventions for handling key material in scripts
#
# This file is sourced, never executed. The caller must already run
# `set -euo pipefail` and define `die` (every script in scripts/ does).
#
# Convention (documented in docs/deployment-lifecycle.md#script-secret-handling):
#
#   1. A secret never travels through argv, an exported variable, stdout, a log
#      or a group/world-readable file. Accepted entry points are: a `stellar
#      keys` profile (the CLI signs from its own store), an interactive prompt,
#      or a file with mode 600 that the script reads and never echoes.
#   2. Every temporary file or directory comes from make_private_dir() (mode
#      700) and is removed by the EXIT/HUP/INT/TERM traps registered below.
#   3. Shell tracing is disabled before key material is touched, and values
#      that reach a CI log are masked first.
# =============================================================================

# ---------------------------------------------------------------------------
# Inline secret detection
# ---------------------------------------------------------------------------

# A Stellar secret seed is "S" followed by 55 base32 characters.
looks_like_secret_seed() {
  [[ "${1:-}" =~ ^S[A-Z2-7]{55}$ ]]
}

# reject_inline_secret <flag-name> <value>
#
# `stellar` would happily accept a raw seed as --source, which puts it in the
# process table, shell history and any CI log that echoes the command. Refuse
# it and point at the keyring instead.
reject_inline_secret() {
  looks_like_secret_seed "${2:-}" || return 0
  die "${1} looks like a Stellar secret seed (S...).
       Secrets must never be passed as arguments: they are visible in 'ps',
       shell history and CI logs. Import the key once with
       'stellar keys add <profile>' (it prompts without echoing), then pass the
       profile name. Use a 600-permission file or Vault for automation."
}

# require_private_file <path>
#
# Key material on disk must not be readable by group or other.
require_private_file() {
  local path="$1" mode
  if [[ ! -f "$path" ]]; then
    die "Key file not found: ${path}"
  fi
  mode="$(stat -c '%a' "$path" 2>/dev/null || stat -f '%Lp' "$path" 2>/dev/null)" || mode=""
  [[ -n "$mode" ]] || die "Could not read the permissions of ${path}."
  if (( (8#${mode} & 8#077) != 0 )); then
    die "Refusing to read ${path}: mode ${mode} lets group/other read it.
       Fix it with: chmod 600 ${path}"
  fi
}

# ---------------------------------------------------------------------------
# Private temporary workspace with guaranteed cleanup
# ---------------------------------------------------------------------------

SECRET_TEMP_PATHS=()

_secret_safety_cleanup() {
  local path
  if (( ${#SECRET_TEMP_PATHS[@]} > 0 )); then
    for path in "${SECRET_TEMP_PATHS[@]}"; do
      [[ -n "$path" ]] && rm -rf -- "$path"
    done
  fi
  SECRET_TEMP_PATHS=()
}

# The EXIT trap fires on success and on any die(); the signal traps cover a
# Ctrl-C or a killed CI job. `exit 129/130/143` keeps the conventional status.
trap '_secret_safety_cleanup' EXIT
trap '_secret_safety_cleanup; exit 129' HUP
trap '_secret_safety_cleanup; exit 130' INT
trap '_secret_safety_cleanup; exit 143' TERM

# make_private_dir <varname> — assign a fresh 700 directory to <varname>.
#
# It must not be called as `dir=$(make_private_dir)`: the registration in
# SECRET_TEMP_PATHS would happen in the command-substitution subshell and the
# EXIT trap in the parent would have nothing to delete. `printf -v` writes the
# variable in the caller's shell.
make_private_dir() {
  local __target="${1:?make_private_dir needs a variable name}"
  local dir
  dir="$(umask 077 && mktemp -d "${TMPDIR:-/tmp}/stellar-secret.XXXXXXXX")" \
    || die "Could not create a private temporary directory under ${TMPDIR:-/tmp}."
  SECRET_TEMP_PATHS+=("$dir")
  printf -v "$__target" '%s' "$dir"
}

# ---------------------------------------------------------------------------
# Tracing and CI masking
# ---------------------------------------------------------------------------

# disable_xtrace
#
# Call at the top of any script or function that reads key material. The
# `{ set +x; } 2>/dev/null` wrapper suppresses the trace line that `set +x`
# would otherwise print itself.
disable_xtrace() {
  case "$-" in
    *x*)
      { set +x; } 2>/dev/null
      printf '[WARN]  shell tracing disabled: this script handles key material\n' >&2
      ;;
  esac
}

# ci_mask <value>...
#
# Ask GitHub Actions to redact a value from the job log. Written to stderr so
# the machine-readable stdout contract of the scripts stays clean; GitHub parses
# workflow commands from the merged step output. No-op on every other CI.
ci_mask() {
  [[ "${GITHUB_ACTIONS:-}" == "true" ]] || return 0
  local value
  for value in "$@"; do
    [[ -n "$value" ]] && printf '::add-mask::%s\n' "$value" >&2
  done
}
