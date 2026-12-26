#!/usr/bin/env bash
# Back up Alexandria:
#   1. WAL-safe SQLite snapshot + .secret_key, age-encrypted to $BACKUP_DIR/daily/ (and monthly/)
#      and copied to $RCLONE_REMOTE/db/ with retention (14 daily, 6 monthly).
#   2. Incremental copy of /data/files/ (ebooks & covers) separately to $RCLONE_REMOTE/files/
#      via an ephemeral rclone container mounting the volume read-only (skipped with --db-only).
set -euo pipefail
source "$(dirname "$0")/lib.sh"

db_only=0
[[ "${1-}" == --db-only ]] && db_only=1

ping="$(env_value BACKUP_PING_URL)"
on_err() {
  local rc=$? # first, before anything resets it
  [[ -z "${tmp_file-}" ]] || rm -f "$tmp_file"
  log "backup failed (exit $rc)"
  ping_url "$ping" /fail
  exit "$rc"
}
trap on_err ERR

recipient="$(require_value AGE_RECIPIENT)"
backup_dir="$(env_value BACKUP_DIR /var/backups/alexandria)"
remote="$(env_value RCLONE_REMOTE)"
keep_daily="$(env_value KEEP_DAILY 14)"
keep_monthly="$(env_value KEEP_MONTHLY 6)"

install -d -m 700 "$backup_dir/daily" "$backup_dir/monthly"

today="$(date -u +%Y-%m-%d)"
month="$(date -u +%Y-%m)"
daily_file="$backup_dir/daily/alexandria-db-${today}.tar.gz.age"
tmp_file="${daily_file}.tmp.$$"

log "snapshotting SQLite + .secret_key and encrypting"
# Snapshot SQLite via Python's online backup API inside the running container and stream tar.gz
# directly into `age`, so plaintext database/keys never touch the host filesystem.
compose exec -T alexandria python -c '
import pathlib, shutil, sqlite3, sys, tarfile, tempfile
data = pathlib.Path("/data")
with tempfile.TemporaryDirectory() as tmp:
    snap = pathlib.Path(tmp) / "alexandria.db"
    src = sqlite3.connect(str(data / "alexandria.db"))
    dst = sqlite3.connect(str(snap))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as tar:
        tar.add(snap, arcname="alexandria.db")
        key = data / ".secret_key"
        if key.is_file():
            tar.add(key, arcname=".secret_key")
' | age -r "$recipient" -o "$tmp_file"
mv "$tmp_file" "$daily_file"
chmod 600 "$daily_file"

monthly_file="$backup_dir/monthly/alexandria-db-${month}.tar.gz.age"
if [[ ! -f "$monthly_file" ]]; then
  cp -p "$daily_file" "$monthly_file"
fi

# Local retention
for f in $(find "$backup_dir/daily" -maxdepth 1 -name 'alexandria-db-*.tar.gz.age' -printf '%f\n' | beyond_retention "$keep_daily"); do
  rm -f "$backup_dir/daily/$f"
done
for f in $(find "$backup_dir/monthly" -maxdepth 1 -name 'alexandria-db-*.tar.gz.age' -printf '%f\n' | beyond_retention "$keep_monthly"); do
  rm -f "$backup_dir/monthly/$f"
done

if [[ -n "$remote" ]]; then
  export_r2_remote
  log "copying encrypted DB backups to $remote/db"
  rclone copy "$backup_dir/daily" "$remote/db/daily"
  rclone copy "$backup_dir/monthly" "$remote/db/monthly"

  for f in $(rclone lsf "$remote/db/daily" --files-only | grep -E '^alexandria-db-.*\.tar\.gz\.age$' | beyond_retention "$keep_daily" || true); do
    rclone deletefile "$remote/db/daily/$f"
  done
  for f in $(rclone lsf "$remote/db/monthly" --files-only | grep -E '^alexandria-db-.*\.tar\.gz\.age$' | beyond_retention "$keep_monthly" || true); do
    rclone deletefile "$remote/db/monthly/$f"
  done

  if [[ $db_only -eq 0 ]]; then
    log "syncing /data/files incrementally to $remote/files (copy-only)"
    docker run --rm \
      -v "${DATA_VOLUME}:/data:ro" \
      -e RCLONE_CONFIG_R2_TYPE \
      -e RCLONE_CONFIG_R2_PROVIDER \
      -e RCLONE_CONFIG_R2_ACL \
      -e RCLONE_CONFIG_R2_NO_CHECK_BUCKET \
      -e RCLONE_CONFIG_R2_ACCESS_KEY_ID \
      -e RCLONE_CONFIG_R2_SECRET_ACCESS_KEY \
      -e RCLONE_CONFIG_R2_ENDPOINT \
      rclone/rclone:1.69 copy /data/files "$remote/files" --transfers 4 --fast-list
  fi
fi

trap - ERR
log "backup complete"
ping_url "$ping"
