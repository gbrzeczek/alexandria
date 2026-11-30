#!/usr/bin/env bash
# Restore an encrypted SQLite + .secret_key archive into the Alexandria data volume:
#
#   deploy/scripts/restore.sh <backup.tar.gz.age> <age-identity-key>
#
# Decrypts first (so a wrong key fails before stopping Alexandria), then stops Alexandria,
# replaces alexandria.db (removing stale -wal/-shm) and .secret_key, and starts Alexandria again.
set -euo pipefail
source "$(dirname "$0")/lib.sh"

archive="${1:?usage: restore.sh <backup.tar.gz.age> <age-key>}"
key_file="${2:?usage: restore.sh <backup.tar.gz.age> <age-key>}"
[[ -f "$archive" ]] || die "archive not found: $archive"
[[ -f "$key_file" ]] || die "key file not found: $key_file"

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT

log "decrypting archive to verify key and integrity"
age -d -i "$key_file" "$archive" | tar -xzf - -C "$tmp_dir"
[[ -f "$tmp_dir/alexandria.db" ]] || die "archive does not contain alexandria.db"

printf 'Type "restore" to replace the live Alexandria database with %s: ' "$archive"
read -r confirm
[[ "$confirm" == "restore" ]] || die "aborted"

log "stopping alexandria"
compose stop alexandria

log "restoring alexandria.db and .secret_key into volume $DATA_VOLUME"
docker run --rm \
  -v "${DATA_VOLUME}:/data" \
  -v "${tmp_dir}:/restore:ro" \
  alpine:3.21 sh -c '
    rm -f /data/alexandria.db /data/alexandria.db-wal /data/alexandria.db-shm
    cp /restore/alexandria.db /data/alexandria.db
    chown 1000:1000 /data/alexandria.db
    if [ -f /restore/.secret_key ]; then
      cp /restore/.secret_key /data/.secret_key
      chown 1000:1000 /data/.secret_key
      chmod 600 /data/.secret_key
    fi
  '

log "starting alexandria"
compose up -d --no-build alexandria
log "restore complete"
