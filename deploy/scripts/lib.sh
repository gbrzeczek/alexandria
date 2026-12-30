# Shared helpers for the deploy scripts. Sourced, not executed.
# shellcheck shell=bash

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$DEPLOY_DIR/.env}"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
die() {
  log "error: $*"
  exit 1
}

# Prints a value from deploy/.env, unless the variable is already set in the environment.
# The file is read, not sourced, so secrets with shell characters stay inert.
env_value() {
  local name="$1" default="${2-}"
  if [[ -n "${!name-}" ]]; then
    printf '%s' "${!name}"
    return
  fi
  local line value
  line="$(grep -E "^${name}=" "$ENV_FILE" 2>/dev/null | tail -n 1 || true)"
  value="${line#*=}"
  value="${value%\"}" value="${value#\"}"
  value="${value%\'}" value="${value#\'}"
  printf '%s' "${value:-$default}"
}

require_value() {
  local value
  value="$(env_value "$1")"
  [[ -n "$value" ]] || die "$1 is not set (deploy/.env)"
  printf '%s' "$value"
}

# Pings a dead man's switch URL (healthchecks.io style: <url> on success, <url>/fail on failure).
ping_url() {
  local url="$1" suffix="${2-}"
  [[ -n "$url" ]] || return 0
  curl -fsS -m 10 --retry 3 -o /dev/null "${url}${suffix}" || log "warning: monitoring ping failed"
}
