#!/usr/bin/env bash
# Uptime check, every 5 minutes from alexandria-healthcheck.timer: requests /api/v1/health
# through homelab-caddy (so TLS and the certificate are checked too) and pings HEALTH_PING_URL.
set -euo pipefail
source "$(dirname "$0")/lib.sh"

host="$(require_value APP_HOST)"
ping="$(env_value HEALTH_PING_URL)"

if curl -fsS -m 10 -o /dev/null "https://$host/api/v1/health"; then
  ping_url "$ping"
else
  log "https://$host/api/v1/health failed"
  ping_url "$ping" /fail
  exit 1
fi
