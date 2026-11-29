# Alexandria

A self-hosted, single-operator, **EPUB-first** multi-library ebook manager packaged as a single Docker container.

Alexandria is designed to run quietly on modest home-server hardware (e.g., an Intel Core i3 or Raspberry Pi / ARM64 mini-PC with no local GPU) behind Tailscale or a private LAN.

## Features

- **Multi-library organization** — Maintain isolated libraries (e.g. *Personal*, *Work*, *Polish*) with nested virtual folders, favorites, sorting, date grouping, multi-selection bulk actions, and diacritic-aware full-text search (SQLite FTS5). Copying a book to another library shares the underlying file without duplicating storage.
- **Immutable originals & deduplication** — Upload `.epub`, `.mobi`, `.azw3`, `.pdf`, `.fb2`, `.docx`, `.rtf`, or `.txt`. Files are deduplicated by SHA-256 under `/data/files/<sha256>/original.<ext>` and never overwritten, so you can re-convert at any time.
- **Automatic EPUB conversion**
  - `.epub` files are validated and run through the UTF-8 & Kindle sanitizer.
  - `.mobi`, `.azw3`, `.fb2`, `.docx`, `.rtf`, `.txt` are converted via Calibre CLI (`ebook-convert`) and sanitized.
  - `.pdf` files are converted via a **bring-your-own-key (BYOK) AI pipeline** using any OpenAI-compatible API (DeepSeek, OpenRouter, Gemini, OpenAI, etc.) with separable **Text** (text PDFs + agentic rescue mode) and **Vision** (scanned PDFs) profiles.
- **Metadata & cover enrichment** — Extracts embedded metadata, cleans noisy filenames, and looks up records/covers from **Biblioteka Narodowa** (`data.bn.org.pl`), **Google Books**, and **Open Library** (cached and rate-limited). Operator edits are never overwritten automatically; updates are written back into `book.epub`.
- **In-app EPUB reader & reading progress** — Inspect converted EPUBs directly in the browser (TOC drawer, paginated/scrolled modes, Light/Sepia/Dark themes, side-by-side original PDF comparison for QA). Resumes where you left off and displays a discrete progress bar along the bottom edge of each book cover.
- **Send to Kindle** — Manage multiple Kindle addresses, send sanitized EPUBs via SMTP (with a one-click Gmail App Password preset and optional image compression for oversized books), and track delivery history per Kindle.
- **Operational polish** — First-run opt-in password authentication (or open mode for private networks), Fernet-encrypted secrets at rest, SMTP & AI connection tests in Settings, and a built-in container healthcheck.

---

## Quick Start (Docker Compose)

Prebuilt multi-architecture images (`linux/amd64` and `linux/arm64`) are published to GitHub Container Registry (`ghcr.io/gbrzeczek/alexandria`).

Create a directory on your server with a `docker-compose.yml`:

```yaml
services:
  alexandria:
    image: ghcr.io/gbrzeczek/alexandria:latest
    container_name: alexandria
    restart: unless-stopped
    ports:
      # Use "127.0.0.1:8000:8000" if placing behind Tailscale Serve or Caddy (recommended).
      - "8000:8000"
    environment:
      ALEXANDRIA_DATA_DIR: /data
      # Optional: skip first-run auth prompt by forcing "password" or "none"
      # ALEXANDRIA_AUTH_MODE: none
    volumes:
      - ./data:/data
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]
      interval: 30s
      timeout: 5s
      start_period: 15s
      retries: 3
```

Make sure `./data` is writable by UID `1000` (the unprivileged `alexandria` user inside the container), then start it:

```bash
mkdir -p data && sudo chown 1000:1000 data
docker compose pull
docker compose up -d
```

Open `http://<server-ip>:8000` to complete first-run setup.

> **Note on image size:** The container bundles the official headless Calibre CLI (`ebook-convert`) for MOBI/AZW3/FB2/DOCX/RTF/TXT conversion, so the compressed download is ~800 MB (~2.2 GB unpacked). Database migrations run automatically on startup.

---

## Private Home Server Setup (Linux + Tailscale)

If you want to access Alexandria from your laptop and phone over HTTPS **without exposing any ports to the public internet**, bind the container to localhost only:

```yaml
    ports:
      - "127.0.0.1:8000:8000"
```

Then pick either Tailscale's built-in domain or your own custom domain:

### Option A: Tailscale Serve (`*.ts.net` — zero extra software)

1. Enable **MagicDNS** and **HTTPS Certificates** in the [Tailscale admin console](https://login.tailscale.com/admin/dns).
2. On your Linux server, publish the local port to your tailnet only:
   ```bash
   sudo tailscale serve --bg http://127.0.0.1:8000
   ```
3. Access Alexandria privately at `https://<your-machine>.<your-tailnet>.ts.net`.

Because `tailscale serve` (unlike `funnel`) is strictly tailnet-only, nothing is reachable from the public internet.

### Option B: Your Own Private Custom Domain (e.g. `books.yourdomain.com`)

You can use your own domain with real Let's Encrypt HTTPS certificates **without opening port 80 or 443 on your router**:

1. **Point DNS to your server's Tailscale IP**
   Find your server's Tailscale IP (`tailscale ip -4`, e.g. `100.88.12.34`) and create a DNS `A` record at your DNS provider (e.g. Cloudflare, DNS-only / grey cloud):
   ```text
   books.yourdomain.com   A   100.88.12.34
   ```
   `100.64.0.0/10` is private Tailscale CGNAT space — devices outside your tailnet cannot connect to it.

2. **Terminate HTTPS privately with Caddy + DNS-01 challenge**
   Using a DNS-01 ACME challenge lets Let's Encrypt issue valid HTTPS certificates for `books.yourdomain.com` purely via your DNS provider's API, with zero inbound internet ports open.

   Example `Caddyfile` (using Caddy built with the Cloudflare DNS module, e.g. `xcaddy` or a custom Docker image):
   ```caddyfile
   books.yourdomain.com {
       tls {
           dns cloudflare {env.CLOUDFLARE_API_TOKEN}
       }
       reverse_proxy 127.0.0.1:8000
   }
   ```
   Bind Caddy to your Tailscale interface (or firewall ports 80/443 on the server to `tailscale0` only, e.g. `sudo ufw allow in on tailscale0 to any port 443 proto tcp`).

   Alexandria already runs with `--proxy-headers` and trusts private/Docker proxy IPs (`FORWARDED_ALLOW_IPS`), so `X-Forwarded-Proto: https` and `Secure` session cookies work automatically.

---

## First-Run Configuration

1. **Access (First-Run Setup):** On your first visit, choose **Protect with a password** (30-day signed `HttpOnly` session cookie with login rate limiting) or **No authentication** (convenient on a single-user Tailscale tailnet). You can change this anytime under **Settings › Access**.
2. **Send to Kindle:**
   - Open **Settings › Email for Kindle**, click **Use Gmail** (or enter your SMTP server), paste a Gmail App Password, click **Test connection**, and save.
   - Add your sender address to Amazon's *Approved Personal Document E-mail List* under *Manage Your Content and Devices › Preferences*.
   - Open **Kindle** in the sidebar to add your `@kindle.com` target(s).
3. **AI PDF Conversion (optional):**
   - Open **Settings › AI models** and configure any OpenAI-compatible provider (DeepSeek, OpenRouter, Gemini, OpenAI). Use **Test connection** on each card to verify credentials before saving.
   - Only needed if you upload PDFs or enable AI title cleanup.
4. **Metadata Catalogues:** Under **Settings › Metadata**, toggle Biblioteka Narodowa, Google Books, and Open Library, plus automatic lookup on upload.

---

## Environment Variables

All settings are optional and prefixed with `ALEXANDRIA_`:

| Variable | Default | Description |
|---|---|---|
| `ALEXANDRIA_DATA_DIR` | `/data` | Directory holding `alexandria.db`, `.secret_key`, and `files/` |
| `ALEXANDRIA_SECRET_KEY` | *(auto-generated)* | Encryption key for secrets at rest & session signing (persisted to `/data/.secret_key` if unset) |
| `ALEXANDRIA_AUTH_MODE` | *(unset)* | Force `password` or `none`, overriding the UI setting |
| `ALEXANDRIA_SESSION_TTL_DAYS` | `30` | Session cookie lifetime in days |
| `ALEXANDRIA_WORKER_CONCURRENCY` | `1` | Parallel background jobs (`convert`, `enrich`, `send`) |
| `ALEXANDRIA_ENRICH_ON_UPLOAD` | `true` | Automatically queue metadata lookup when books are uploaded |
| `ALEXANDRIA_CALIBRE_TIMEOUT_SECONDS` | `900` | Max seconds per Calibre conversion |
| `ALEXANDRIA_AI_MAX_TOKENS_PER_JOB` | `2000000` | Token cap per PDF AI conversion job |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` | Proxy IPs trusted for `X-Forwarded-*` headers |

---

## Upgrading & Backups

### Upgrading
```bash
docker compose pull
docker compose up -d
```
Alembic migrations run automatically on startup.

### Backups
All persistent state lives inside `/data`:
- `/data/alexandria.db` — SQLite database (WAL mode)
- `/data/.secret_key` — Fernet key encrypting stored SMTP passwords, AI keys, and password hash (**back this up alongside the DB**, or stored secrets will need to be re-entered)
- `/data/files/` — Content-addressed original ebooks, converted EPUBs, and covers

For a clean SQLite snapshot without stopping the container:
```bash
sqlite3 ./data/alexandria.db ".backup './alexandria-backup.db'"
```
Or stop the container briefly (`docker compose stop`) and archive the entire `./data` directory with `rsync` / `restic` / `borg`.

---

## Building from Source & Local Development

To build the Docker image locally instead of pulling from GHCR:
```bash
git clone https://github.com/gbrzeczek/alexandria.git
cd alexandria
docker compose up -d --build
```

For local development (Python 3.12 + `uv`, Node 22):
```bash
# Backend (http://127.0.0.1:8000)
cd backend && uv run uvicorn app.main:app --reload --port 8000

# Frontend (http://localhost:5173, proxies /api to :8000)
cd frontend && npm ci && npm run dev
```

See [SPEC.md](./SPEC.md) for the full technical specification and architecture details.
