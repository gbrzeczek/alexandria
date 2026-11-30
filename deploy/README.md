# Production Deployment (`debianhome`)

Alexandria runs as a single container on `debianhome`, reachable **only inside the Tailscale tailnet** through the shared Caddy edge in `gbrzeczek/homelab`:

```text
device (Tailscale) ──tailnet──▶ debianhome 100.x.y.z:443
                                └─ homelab-caddy (gbrzeczek/homelab, TLS via Cloudflare DNS-01)
                                   └─ alexandria :8000 (via external network tailnet-proxy)
                                      └─ alexandria_data (/data: SQLite DB, .secret_key, files/)
```

## How deploys work

On every push to `main`, `ci.yml` runs backend/frontend tests and `deploy-files` checks, then calls `deploy.yml`:
1. Builds and pushes `ghcr.io/gbrzeczek/alexandria:<sha>` and `:latest`.
2. When repository variable `DEPLOY_ENABLED` is `true`, joins the tailnet as ephemeral `tag:ci`, writes `deploy/.env` from the `production` GitHub environment, SSHes to `debianhome` (`/opt/apps/alexandria`), swaps `deploy/`, takes a pre-migration SQLite backup (when `AGE_RECIPIENT` is set), pulls & starts the new image, and verifies `http://127.0.0.1:8000/api/v1/health`.

## Backups

`deploy/scripts/backup.sh` separates database security from bulk ebook storage:
- **SQLite + `.secret_key` (encrypted):** snapshots `/data/alexandria.db` via Python's online `sqlite3.Connection.backup()` API inside the running container, streams `alexandria.db` + `.secret_key` straight into `age -r "$AGE_RECIPIENT"` (14 daily + 6 monthly retention locally and in `$RCLONE_REMOTE/db/`).
- **`/data/files/` (incremental copy, unencrypted):** copies new content-addressed ebook/cover hashes to `$RCLONE_REMOTE/files/` using an ephemeral `rclone/rclone` container mounting `alexandria_data` read-only. Copy-only (never deletes remote files if the local disk is wiped).

Enable the nightly backup and 5-minute healthcheck timers on `debianhome`:
```bash
sudo /opt/apps/alexandria/deploy/systemd/install.sh deploy
```

## Restore

```bash
sudo -iu deploy
cd /opt/apps/alexandria
deploy/scripts/restore.sh /var/backups/alexandria/daily/<file>.tar.gz.age /dev/shm/backup.key
```
To restore `/data/files/` from R2 into a fresh volume:
```bash
deploy/scripts/r2.sh copy r2:alexandria-backups/files /tmp/alexandria-files
```
