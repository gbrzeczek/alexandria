# Production Deployment (`debianhome`)

Alexandria runs as a single container on `debianhome`, reachable **only inside the Tailscale tailnet** through the shared Caddy edge in `gbrzeczek/homelab`:

```text
device (Tailscale) ──tailnet──▶ debianhome 100.x.y.z:443
                                └─ homelab-caddy (gbrzeczek/homelab, TLS via Cloudflare DNS-01)
                                   └─ alexandria :8000 (via external network tailnet-proxy)
                                      └─ alexandria_data (/data: SQLite DB, .secret_key, files/)
```

## How deploys work

On every push to `main`, `ci.yml` runs the backend/frontend tests and the `deploy-files` checks, then calls `deploy.yml` (also available as Actions → Deploy → Run workflow). It only calls the shared workflows in [gbrzeczek/homelab-actions](https://github.com/gbrzeczek/homelab-actions), whose README has the details:

1. Build and push `ghcr.io/gbrzeczek/alexandria:<sha>` and `:latest`.
2. Join the tailnet as `tag:ci` through Tailscale workload identity federation and log in over Tailscale SSH. The repository stores no Tailscale or SSH credentials.
3. Ship `deploy/` plus a generated `.env` to `/opt/apps/alexandria-prod/current/`; the deploy before it moves to `previous/`.
4. Run `hooks/pre-up`: a pre-migration SQLite backup, only when `AGE_RECIPIENT` is set. If it fails, the deploy stops and nothing changes.
5. Run `docker compose up -d --wait`. If the container isn't healthy within 180 s, roll back to `previous/`. A rollback restores the image, not the database: after a failed deploy that included a migration, restore the pre-migration backup too.

**The app name is `alexandria-prod`, not `alexandria`.** It is the Compose project name, so the library lives in the volume `alexandria-prod_alexandria_data`. Deploying under another name would start with an empty library.

### Settings

`.env` holds every variable and secret of the repository's `production` environment. Names and defaults: [`.env.prod.example`](.env.prod.example). `APP_HOST` is needed by the healthcheck timer; the rest is optional, but **without `AGE_RECIPIENT` there are no backups**.

### On the server

```bash
docker compose -p alexandria-prod ps
docker compose -p alexandria-prod logs -f alexandria
```

Rolling back by hand: see *On the server* in the homelab-actions README, with app `alexandria-prod` and compose file `docker-compose.prod.yml`.

## Backups

`deploy/scripts/backup.sh` separates database security from bulk ebook storage:
- **SQLite + `.secret_key` (encrypted):** snapshots `/data/alexandria.db` via Python's online `sqlite3.Connection.backup()` API inside the running container, streams `alexandria.db` + `.secret_key` straight into `age -r "$AGE_RECIPIENT"` (14 daily + 6 monthly retention locally and in `$RCLONE_REMOTE/db/`).
- **`/data/files/` (incremental copy, unencrypted):** copies new content-addressed ebook/cover hashes to `$RCLONE_REMOTE/files/` using an ephemeral `rclone/rclone` container mounting `alexandria_data` read-only. Copy-only (never deletes remote files if the local disk is wiped).

To turn backups on:

1. In the `production` environment set `AGE_RECIPIENT`, `RCLONE_REMOTE`, `R2_ENDPOINT`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY`, then deploy. Without the R2 values, only the database is backed up, and only to the server's own disk.
2. On `debianhome`, install `age` and `rclone`, and create the backup directory:
   ```bash
   sudo apt install age rclone
   sudo install -d -o deploy -g deploy -m 700 /var/backups/alexandria
   ```
   Do this before the deploy in step 1: from then on `hooks/pre-up` runs a backup, and a failing backup stops the deploy.
3. Enable the nightly backup and 5-minute healthcheck timers:
   ```bash
   sudo /opt/apps/alexandria-prod/current/systemd/install.sh deploy
   ```
4. Run one now and check it arrived:
   ```bash
   sudo systemctl start alexandria-backup.service
   sudo -u deploy /opt/apps/alexandria-prod/current/scripts/r2.sh lsf r2:alexandria-backups/db/daily
   ```

## Restore

```bash
sudo -iu deploy
cd /opt/apps/alexandria-prod/current
scripts/restore.sh /var/backups/alexandria/daily/<file>.tar.gz.age /dev/shm/backup.key
```
To restore `/data/files/` from R2 into a fresh volume:
```bash
scripts/r2.sh copy r2:alexandria-backups/files /tmp/alexandria-files
```
