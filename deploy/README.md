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
4. Back up the library with `homelab-backup` ([below](#backups)). If that fails, the deploy stops and nothing changes.
5. Run `docker compose up -d --wait`. If the container isn't healthy within 180 s, roll back to `previous/`. A rollback restores the image, not the database: after a failed deploy that included a migration, restore the pre-migration backup too.

**The app name is `alexandria-prod`, not `alexandria`.** It is the Compose project name, so the library lives in the volume `alexandria-prod_alexandria_data`. Deploying under another name would start with an empty library.

### Settings

`.env` holds every variable and secret of the repository's `production` environment. Names and defaults: [`.env.prod.example`](.env.prod.example). `APP_HOST` is needed by the healthcheck timer; the rest is optional.

### On the server

```bash
docker compose -p alexandria-prod ps
docker compose -p alexandria-prod logs -f alexandria
```

Rolling back by hand: see *On the server* in the homelab-actions README, with app `alexandria-prod` and compose file `docker-compose.prod.yml`.

### Healthcheck timer

Requests the app through Caddy every 5 minutes and pings `HEALTH_PING_URL`:

```bash
sudo /opt/apps/alexandria-prod/current/systemd/install.sh deploy
```

## Backups

The server's shared [homelab-backup](https://github.com/gbrzeczek/homelab/blob/main/backup/README.md) service backs up the database, the book files and `.secret_key`, encrypted, to Cloudflare R2: nightly and before each deploy. It reads the `homelab.backup.*` labels in `docker-compose.prod.yml`, so Alexandria has no backup code or credentials. It keeps about three months, tests a restore every 30 days, and alerts when a backup fails.

```bash
sudo docker exec homelab-backup homelab-backup status                # last backup and restore test
sudo docker exec homelab-backup homelab-backup run alexandria-prod   # back up now
sudo docker exec homelab-backup homelab-backup test alexandria-prod  # restore test; production is untouched
```

## Restore

1. Back up the current state (`run alexandria-prod`, above), then get the backup you want. `list alexandria-prod` shows the IDs; without one, `export` takes the newest:
   ```bash
   umask 077; mkdir restore && cd restore
   sudo docker exec homelab-backup homelab-backup export alexandria-prod <id> | tar -x
   ```
   The database copy is under `alexandria-files/sqlite-snapshots/`, everything else under `alexandria-files/data/`.
2. `sudo docker compose -p alexandria-prod stop alexandria`.
3. In the volume, replace `/data/alexandria.db`, delete any `alexandria.db-wal` and `alexandria.db-shm`, and replace `/data/files` and `/data/.secret_key`. Everything must be owned by `1000:1000`, and `.secret_key` have mode 600.
4. `sudo docker compose -p alexandria-prod start alexandria`.
