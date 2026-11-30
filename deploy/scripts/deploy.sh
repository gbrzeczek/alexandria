#!/usr/bin/env bash
# Deploys the Alexandria image named in deploy/.env (IMAGE_TAG): ensures tailnet-proxy exists,
# pulls the image if missing, takes a pre-migration SQLite backup when configured, starts the
# container (which runs Alembic migrations on startup), and waits for /api/v1/health.
#
#   deploy/scripts/deploy.sh
#   deploy/scripts/deploy.sh --no-backup
set -euo pipefail
source "$(dirname "$0")/lib.sh"

backup=1
[[ "${1-}" == --no-backup ]] && backup=0

if ! docker network inspect tailnet-proxy >/dev/null 2>&1; then
  log "creating shared Docker network tailnet-proxy"
  docker network create tailnet-proxy >/dev/null
fi

for image in $(compose config --images); do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    log "pulling $image"
    DOCKER_CONFIG="${DOCKER_PULL_CONFIG:-${DOCKER_CONFIG:-$HOME/.docker}}" docker pull -q "$image" >/dev/null
  fi
done

if [[ $backup -eq 1 && -n "$(compose ps -q alexandria)" && -n "$(env_value AGE_RECIPIENT)" ]]; then
  log "backing up SQLite before migrations"
  "$DEPLOY_DIR/scripts/backup.sh" --db-only
fi

log "starting alexandria $(env_value IMAGE_TAG local)"
compose up -d --no-build --remove-orphans

port="$(env_value API_PORT 8000)"
for _ in $(seq 60); do
  if curl -fs -m 5 -o /dev/null "http://127.0.0.1:$port/api/v1/health"; then
    log "healthy"
    docker image prune -f >/dev/null
    exit 0
  fi
  sleep 2
done
compose logs --tail 50 alexandria
die "alexandria did not become healthy"
