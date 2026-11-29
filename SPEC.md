# Alexandria — Technical Specification

## 1. Overview

Alexandria is a self-hosted, single-operator, multi-library ebook management web application with an **EPUB-first** workflow.

Core capabilities:
- Ingest ebooks in multiple formats while preserving originals.
- Auto-convert non-EPUB files to sanitized EPUB (Calibre CLI for standard formats; provider-agnostic BYOK AI pipeline for PDFs).
- Clean titles/metadata and fetch cover art (with strong Polish and English support).
- Organize books across isolated libraries with nested virtual folders, favorites, sorting, and full-text search.
- Inspect EPUBs (and original PDFs) directly in the browser.
- Send EPUBs to multiple Kindle devices/accounts via SMTP and track delivery history.

Target runtime: single Docker container on modest home-server hardware (e.g., Intel Core i3, 8 GB RAM; no local LLM inference), accessed over Tailscale / private network (with DNS).

---

## 2. Tech Stack & Deployment

- **Backend:** Python 3.12+, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x, Alembic, SQLite (WAL mode + FTS5).
- **Frontend:** Vue 3 (Composition API, `<script setup>`), TypeScript, Vite, Pinia, Vue Router, Tailwind CSS, `epubjs` (in-app EPUB reader).
- **Conversion & Media Tooling:**
  - Calibre CLI (`ebook-convert`) for `.mobi`, `.azw3`, `.fb2`, `.docx`, `.rtf`, `.txt`.
  - Python packages: `pymupdf` (`fitz`), `pdfplumber`, `ebooklib`, `lxml`, `beautifulsoup4`, `Pillow`, `httpx`, `openai` (OpenAI-compatible client).
- **Packaging:** Multi-stage `Dockerfile` (Node stage builds Vue SPA → Python + Calibre CLI runtime serves API, static SPA, and in-process background job worker) + `docker-compose.yml`. Calibre is the official self-contained build, pinned by version and SHA-256 per architecture (amd64/arm64) in the `Dockerfile` and run headless with `QT_QPA_PLATFORM=offscreen`; upgrading means bumping the version and both digests. It bundles its own Qt, so it is still most of the image's size (≈2.2 GB total).
- **Runtime configuration (env, `ALEXANDRIA_*`):** `DATA_DIR`, `SECRET_KEY`, `WORKER_CONCURRENCY` (default 1; 0 disables the worker threads), `JOB_MAX_ATTEMPTS` (default 3), `CALIBRE_BIN`, `CALIBRE_TIMEOUT_SECONDS` (900), `AI_REQUEST_TIMEOUT_SECONDS` (180), `AI_MAX_TOKENS_PER_JOB` (2,000,000), `AI_TEXT_CHUNK_CHARS` (12,000), `AI_VISION_BATCH_PAGES` (4), `AGENTIC_MAX_ITERATIONS` (6), `AGENTIC_RUN_TIMEOUT_SECONDS` (300), `AGENTIC_DEFAULT_TIME_LIMIT_MINUTES` (20).
- **Persistence:** Single mounted volume `/data`:
  - `/data/alexandria.db` — SQLite database
  - `/data/files/<sha256>/` — content-addressed assets (`original.<ext>`, `book.epub`, `cover.webp`)

---

## 3. Functional Specification

### 3.1 Multi-Library Support
- `libraries` is a first-class entity with a quick switcher in the UI.
- Each library maintains its own:
  - Nested folder hierarchy
  - Book entries (metadata overrides, favorites)
  - Default Kindle target(s)
  - Optional watched inbox folder path
- **Copy to library:** Users can copy a book into another library; the new `books` row references the same underlying `book_assets` row without duplicating files or re-running conversion.

### 3.2 Ingest & Storage
- Supported input formats: `.epub`, `.mobi`, `.azw3`, `.pdf`, `.fb2`, `.docx`, `.rtf`, `.txt`.
- Ingest methods:
  - Web UI multi-file drag-and-drop upload into the active library (and optional target folder).
  - Optional filesystem watched inbox folder per library.
- Deduplication:
  - Compute SHA-256 of uploaded original file.
  - Reuse existing `book_assets` if the hash already exists on disk; warn/skip if the asset already exists in the same library.
- **Immutability of originals:** `original.<ext>` is never modified or deleted by conversions or metadata write-backs, allowing re-conversion at any time.

### 3.3 Auto-Conversion Pipeline
- Runs asynchronously via a persistent SQLite-backed job queue (`jobs` table) with bounded worker concurrency (default: 1 worker, `ALEXANDRIA_WORKER_CONCURRENCY`). Request handlers only enqueue; uploading a new file enqueues its conversion (mode `auto`), and a file already converted for another library is reused without a second job.
- **Job lifecycle:** `queued` → `running` → `succeeded` | `failed` | `cancelled`. Jobs record `progress` (0–1), a one-line `progress_message` and a timestamped `log_text`. Cancelling a queued job removes it; cancelling a running job sets `cancel_requested`, which the worker notices within a second (child processes are killed). Retry re-queues a failed or cancelled job at the back of the queue. On startup, jobs a crashed process left `running` are re-queued, or failed after `JOB_MAX_ATTEMPTS`; on graceful shutdown, running jobs go back to the queue. Only one active `convert` job per asset.
- **Conversion status:** `books.conversion_status` mirrors the asset for every library holding it: `pending` → `queued` → `converting` → `ready` | `failed`. A failed or cancelled *re*conversion leaves an existing `book.epub` in place and the status `ready`. The new EPUB is built in a job work directory under `<data>/tmp/` and moved into place atomically, and empty `books.language` is filled from the detected language.
- Format routing:
  1. **`.epub`**: Validate structure and run the EPUB UTF-8/Kindle sanitizer.
  2. **`.mobi`, `.azw3`, `.fb2`, `.docx`, `.rtf`, `.txt`**: Convert via Calibre `ebook-convert`, then run the EPUB sanitizer.
  3. **`.pdf`**: Convert via the **BYOK AI Converter** (configurable OpenAI-compatible endpoints supporting DeepSeek, OpenRouter, Gemini, OpenAI, etc.):
     - **Configuration:** Separate optional profiles for:
       - **Text model** (e.g., `deepseek-chat` via DeepSeek or OpenRouter) — text cleanup, chapter detection, metadata cleanup, agentic scripting.
       - **Vision model** (e.g., `gemini-2.5-flash` or `qwen-vl` via OpenRouter) — OCR/transcription of scanned or layout-heavy PDF pages.
     - **Mode A — Structured Pipeline (default):**
       - Inspect PDF with `pymupdf` to classify as text-based vs. scanned/image-based (per-page or document-level).
       - *Text PDFs:* Extract text blocks, TOC, and embedded images → chunk and send to Text model to strip running headers/footers, repair broken lines and Polish/English hyphenation, and mark chapter headings → pack into EPUB with `ebooklib`.
       - *Scanned PDFs:* Render pages as images → send in batches to Vision model to transcribe into clean semantic Markdown/XHTML preserving diacritics and structure → pack into EPUB.
       - A page is "scanned" when it has under 60 characters of text and at least one image. Without a text model, a configured vision model reads every page. Page 1 is rendered as the EPUB cover. Embedded images inside text PDFs are not carried over yet.
       - Each job has a token cap (`AI_MAX_TOKENS_PER_JOB`); a reconvert may override the model name (applies to the Text model).
       - With no AI profile configured, PDF conversion fails with a message pointing to Settings.
     - **Mode B — Agentic Rescue (manual trigger):**
       - For complex PDFs where Mode A produces poor output.
       - LLM inspects sample pages/layout diagnostics, generates a tailored Python extraction script, executes it inside a constrained subprocess (isolated temp working dir, hard timeout, strict iteration/token cap, preinstalled `pymupdf`, `pdfplumber`, `beautifulsoup4`, `ebooklib`, `Pillow`), inspects validation results, and produces `book.epub`.
       - Sandbox: a fresh work directory per run holding a read-only copy of the PDF; `python -I` with a scrubbed environment (no secrets; HOME/TMPDIR inside the work dir); CPU, file-size and open-file limits; process group killed on timeout or cancel; an audit hook refuses writes/renames/deletes outside the work directory, network access, subprocesses and `ctypes` (PyMuPDF's C-level save methods are path-checked too). This is defence in depth, not a hardened jail; the container's unprivileged user and read-only originals remain the outer boundary.
       - Each run's `output.epub` is sanitized and scored by how much of the PDF's own text it contains (accepted at 85–130%); the score and errors go back to the model. Requires a text layer (otherwise use Mode A with a vision model). Limits: `AGENTIC_MAX_ITERATIONS`, a per-run timeout, and a wall-clock limit chosen per run (10/20/40 minutes).
- **Sanitizer details:** decodes every XHTML/CSS/OPF/NCX whatever its real encoding (BOM, declaration, else UTF-8, else the best of Windows-1250 / ISO-8859-2 / Windows-1252 by Polish-letter scoring), repairs UTF-8 that was mis-decoded once ("Å‚" → "ł"), rebuilds malformed HTML as XHTML, fixes HTML media types, drops manifest/spine entries whose files are missing, fills a missing title/identifier/language, regenerates a missing or unreadable NCX (EPUB 2) or nav document (EPUB 3), writes `mimetype` first and stored, and rejects DRM-protected EPUBs (font obfuscation is fine). TXT files are passed to Calibre with an explicit `--input-encoding` detected the same way.
- UI displays real-time job progress/logs (Jobs view: Running with live log, Queued, Needs attention, Finished today / Earlier; a running count in the sidebar) and allows re-triggering conversion from `original.<ext>` with a selected mode/model ("Reconvert…" on the book page). Covers whose book has no usable EPUB carry a small marker (pending/queued, pulsing while converting, red when failed) and a status line in the hover overlay.

### 3.4 Metadata Cleanup & Cover Art Enrichment
- Supported languages: primarily **Polish** and **English** (UTF-8 throughout, diacritic-aware search and sorting).
- Automatic pipeline on ingest (and re-runnable manually):
  1. **Embedded extraction:** Read title, author, language, ISBN, description, and cover from EPUB OPF / MOBI EXTH / PDF metadata.
  2. **Cleanup & inference:** Clean noisy filenames (brackets, release tags, underscores, format suffixes) using heuristics and, if configured, a fast Text model pass over filename + opening pages.
  3. **External lookup (pluggable, cached, rate-limited):**
     - **Biblioteka Narodowa API** (`data.bn.org.pl`) — authoritative Polish bibliographic records.
     - **Lubimyczytać** — Polish covers, descriptions, series metadata.
     - **Google Books & Open Library** — English & ISBN fallback + covers.
  4. **Cover handling:** Save normalized cover image (`cover.webp`) alongside asset; support manual cover upload or URL import.
- **EPUB write-back:** Embed updated title, author, language, description, and cover into `book.epub` metadata so Kindle and external readers display clean information.

### 3.5 Organization, Search & Sorting
- **Folders:** Nested virtual folder tree per library (`parent_id` self-reference); drag-and-drop or action menu to move books/folders.
- **Favorites:** Per-book `is_favorite` boolean.
- **No reading progress:** Alexandria does not track reading status or position. Amazon offers no public API to sync Kindle reading progress, and a manually maintained status is not worth the UI weight. Revisit only if a reliable sync source appears.
- **Sorting:** Date added (`created_at`), title, author, publication year, and last sent date.
- **Grouping (optional view setting):** Group the grid by date added into sections (Today, This week, then one section per month, e.g. "November 2026"). Only available when sorting by date added; grouping is computed client-side from `created_at` in the operator's local time zone, and section headers stay sticky while scrolling.
- **Multi-selection:** Books are selectable for bulk actions:
  - Shift+drag anywhere on the grid draws a marquee (a Shift+press that doesn't move past 4px is treated as Shift+click); every cover it touches is selected live as the marquee moves (hit-testing against cached cover rects, updated once per animation frame), and the grid auto-scrolls when dragging near the top/bottom edge.
  - Selected covers return to full color with an oxblood ring and a check badge; once anything is selected, the other covers show empty check circles. When grouped by date, each section header offers "Select" for that section.
  - Cmd/Ctrl+click toggles one book, Shift+click selects a range, Cmd/Ctrl+A selects all visible books, Esc clears.
  - Shift+Cmd/Ctrl+drag adds to the existing selection instead of replacing it.
  - While a selection exists, a floating action bar offers: Send to Kindle, Move to folder, Copy to library, Favorite, Delete. Bulk actions are enqueued as jobs where they touch the worker (send, convert; the API supports `convert`, the bar does not offer it yet).
- **Filtering:** By folder, favorites only, format, language, tag/series, conversion status, sent/unsent. Filters live behind a filter control, not as top-level chips.
- **Search:** SQLite FTS5 index over `title`, `author`, `series`, `isbn`, `original_filename`, and `notes`.

### 3.6 In-App EPUB Reader
- Built into the Vue frontend (`epubjs`) to inspect converted EPUBs directly in the browser.
- Features:
  - Table of contents drawer
  - Paginated and scrolled reading modes
  - Adjustable font size and Light / Sepia / Dark themes
  - Quick view toggle to open `original.pdf` (when applicable) for side-by-side conversion QA

### 3.7 Send to Kindle & Delivery History
- **Targets:** Manage multiple named Kindle destinations (`name`, `email` e.g. `user@kindle.com`). Each library may configure a default target.
- **Transport:** Standard **SMTP** (`host`, `port`, TLS/STARTTLS, `username`, `password`, `from_email`) with a one-click **Gmail App Password** preset (`smtp.gmail.com:587`, STARTTLS).
- **Pre-flight pipeline:**
  1. Verify `book.epub` exists (if not, prompt/enqueue conversion first).
  2. Run **EPUB UTF-8 & Kindle sanitizer**:
     - Ensure every XHTML/HTML spine document declares `<?xml version="1.0" encoding="utf-8"?>` and `<meta charset="utf-8"/>`.
     - Validate OPF/NCX/nav structure and UTF-8 encoding (prevents Amazon silent E999 rejections and Polish diacritic mojibake).
  3. Check attachment size against configurable limit (default 20 MB raw / ~25 MB MIME). Offer optional image compression pass to fit oversized EPUBs under the limit.
- **Delivery history:** Record every attempt in `send_logs` (`book_id`, `kindle_target_id`, `sent_at`, `file_size_bytes`, `status`, `error_message`). Display latest send badge per target on book cards/detail views and full history log.

### 3.8 Configuration, Secrets & Authentication
- Settings stored in SQLite `settings` table; secrets (`smtp_password`, AI API keys) encrypted at rest via Fernet using `ALEXANDRIA_SECRET_KEY` (any string; a non-Fernet value is stretched with SHA-256; auto-generated into `/data/.secret_key` with mode 0600 if not provided via env var). Secrets are always masked in API responses (`sk-…4f2a`: a short prefix and the last four characters) and never logged; provider error messages are scrubbed of the key. Keys: `ai.text` / `ai.vision` hold `{base_url, model}`, the API key lives in its own secret row (`ai.text.api_key`, `ai.vision.api_key`). A key that no longer decrypts (rotated secret) is reported as unreadable, not returned.
- **Opt-in single-operator auth (first-run setup):**
  - On first launch, a setup screen lets the operator either **enable password auth** (set a single password, stored hashed with `argon2`/`scrypt` in SQLite) or explicitly choose **no authentication** (for private Tailscale/LAN-only deployments). Can be changed later in Settings or overridden via `ALEXANDRIA_AUTH_MODE` (`password` | `none`).
  - When enabled: `POST /api/v1/auth/login` sets an `HttpOnly`, `SameSite=Lax` signed session cookie (30-day TTL) with IP rate-limiting on login attempts. All `/api/v1/*` routes except `/health`, `/auth/status`, `/auth/setup`, and `/auth/login` require a valid session.

### 3.9 Visual Design
- **Direction:** Editorial and bookish, minimal chrome; the covers are the content. Hairlines and whitespace instead of boxes and shadows.
- **Palette ("Parchment + Oxblood"):**
  | Token | Value | Use |
  |---|---|---|
  | `ground` | `#F3EADA` | Page background (parchment) |
  | `ground-sunk` | `#EBDFC9` | Sidebar |
  | `line` | `#DDCFB6` | Hairlines, dividers |
  | `ink` | `#1F1B16` | Primary text |
  | `ink-muted` | `#6F6556` | Secondary text, inactive nav (4.8:1 on ground) |
  | `accent` | `#7F2A33` | Oxblood: primary button, wordmark, active marker, icons |
  | `accent-hover` | `#6A2029` | Primary button hover |
  | `on-accent` | `#FBF5EC` | Text on oxblood |
  | `danger` | `#C0392B` | Errors (kept distinct from oxblood) |
- **Accent amount ("Balanced"):** Oxblood for the wordmark, toolbar icons, the active nav dot, the single primary action per view, and a hairline under the page title. Never for large surfaces.
- **Covers:** At rest, covers render as an oxblood duotone: a static SVG filter (`#oxblood-duotone` in `index.html`: luminance mapped from deep oxblood shadows through the accent to parchment highlights) applied with CSS `filter: url(#oxblood-duotone)` to `cover.webp`. On hover/focus the cover returns to full color by fading in an unfiltered copy stacked on top (opacity only; never animate `filter` itself), lifts 2px, and an ink overlay slides up with title, author and quick actions (read, favorite, send). On touch-only devices (`hover: none`) a quiet caption with title, author and favorite stays on the bottom edge of every cover, a tap opens the book, and a long-press toggles selection. On hybrid devices (touch screen + hover), the first tap reveals the overlay and the second opens the book.
- **Typography:** Three faces, each with one job. All are free on Google Fonts and cover Polish diacritics; self-host them (WOFF2, subset to Latin + Latin Extended) so the app works offline and text doesn't jump when fonts load.
  - **EB Garamond** (display serif): wordmark, page and book titles, author names, italic links and tags. It has a small x-height, so set it about 10–15% larger than a typical text face (or use `font-size-adjust: .46`).
  - **Literata** (reading serif): long reading text, i.e. the in-app reader and book descriptions.
  - **Instrument Sans** (UI sans): controls, labels, metadata and numbers. Section labels are small-caps style (uppercase, `letter-spacing: .08em`, 11px).
- **Controls:** 2px corners; primary = oxblood fill; secondary = hairline outline; links = italic serif with an underline that draws in on hover; text fields = bottom hairline only.
- **Helper text:** Explanations, technical details and hints (protocols, where data came from, what an action does behind the scenes) live in tooltips behind a small ⓘ button, not inline. Tooltips open on hover after ~300 ms and on keyboard focus immediately, close on Esc, and never hold information needed to finish a task. Error and status messages stay inline.
- **Motion and responsiveness:** Smooth and calm, never laggy.
  - Feedback within one frame: hover, press and selection states change instantly; nothing waits on the network to look pressed (optimistic UI, then reconcile).
  - Durations: 120 ms for color/hover, 160–240 ms for overlays, popovers and panels, up to 320 ms for page transitions. One easing curve, `cubic-bezier(.2,.7,.2,1)`; exits are faster than entrances.
  - Animate only `transform` and `opacity` (compositor-only). No animated `filter`, `box-shadow`, `width/height` or layout properties on lists or grids.
  - Route changes use the View Transitions API (Vue Router hook), crossfading the content area and morphing the clicked cover into the book-detail cover; the sidebar stays put. Fall back to an instant switch where unsupported.
  - Scrolling is native: no scroll-jacking, smooth scrolling only for in-page anchors and "scroll to top", scroll position restored on Back.
  - Zoom and resize: the grid reflows from its container width (columns fit a minimum cover width; tighter gaps below ~560 px) and keeps the first visible cover at the same screen position when the column count changes, so browser zoom never makes the content jump. Below the `md` breakpoint (phones or a zoomed-in desktop) the sidebar becomes a slide-in drawer opened from a menu button.
  - Large libraries stay at 60 fps: virtualize the grid beyond ~200 covers, lazy-load covers with `loading="lazy"` + `decoding="async"` and a dominant-color placeholder, use `content-visibility: auto` for offscreen sections, and debounce search input (~120 ms) while showing the previous results.
  - Prefetch book detail data on cover hover/focus so opening a book feels instant.
  - Respect `prefers-reduced-motion`: replace movement with short opacity fades or none.
- **Component base:** Headless primitives (Reka UI or Ark UI) styled with the tokens above; no off-the-shelf themed component kit.

---

## 4. Data Model (SQLite)

| Table | Key Columns | Notes |
|---|---|---|
| `libraries` | `id`, `name`, `slug` (UNIQUE), `default_kindle_target_id`, `inbox_path`, `created_at` | First-class workspace switcher |
| `folders` | `id`, `library_id` (FK), `parent_id` (FK self, nullable), `name`, `created_at` | Unique `(library_id, parent_id, name)` |
| `book_assets` | `id`, `original_sha256` (UNIQUE), `original_filename`, `original_format`, `original_size_bytes`, `epub_ready`, `epub_size_bytes`, `cover_path`, `created_at` | Content-addressed files on disk |
| `books` | `id`, `library_id` (FK), `asset_id` (FK), `folder_id` (FK, nullable), `title`, `author`, `series`, `series_index`, `language`, `isbn`, `published_year`, `description`, `notes`, `is_favorite`, `conversion_status`, `created_at`, `updated_at` | Unique `(library_id, asset_id)`; `conversion_status` ∈ `pending`, `queued`, `converting`, `ready`, `failed` |
| `books_fts` | Virtual FTS5 table (`rowid` = `books.id`) indexing `title`, `author`, `series`, `isbn`, `original_filename`, `notes` | Synced by the service layer; text is diacritic-folded in Python (e.g. `ł`→`l`) before indexing and querying |
| `kindle_targets` | `id`, `name`, `email`, `created_at` | Reusable across libraries |
| `send_logs` | `id`, `book_id` (FK), `kindle_target_id` (FK), `sent_at`, `file_size_bytes`, `status`, `error_message` | Tracks all Send-to-Kindle attempts |
| `jobs` | `id`, `type`, `asset_id` (FK, nullable, SET NULL), `book_id` (FK, nullable, SET NULL), `payload_json`, `status`, `progress`, `progress_message`, `log_text`, `error_message`, `attempts`, `cancel_requested`, `created_at`, `started_at`, `finished_at` | SQLite-backed worker queue (`convert`, `enrich`, `send`, `compress`); statuses `queued`/`running`/`succeeded`/`failed`/`cancelled`; log capped at 256 KB (tail kept) |
| `settings` | `key` (PK), `value_json`, `is_secret`, `updated_at` | SMTP, AI provider profiles, app prefs |

---

## 5. REST API Surface (`/api/v1`)

- **Health & Auth:** `GET /health`, `GET /auth/status`, `POST /auth/setup`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
- **Libraries:** `GET /libraries`, `POST /libraries`, `PATCH /libraries/{id}`, `DELETE /libraries/{id}`
- **Folders:** `GET /libraries/{id}/folders`, `POST /libraries/{id}/folders`, `PATCH /folders/{id}` (rename and/or move via `parent_id`), `DELETE /folders/{id}` (removes the subtree; books inside move up to the deleted folder's parent)
- **Books:**
  - `GET /libraries/{id}/books` (query: `folder_id`, `include_subfolders` (default true), `q`, `favorite`, `format` (repeatable), `language` (repeatable), `conversion_status`, `sent`, `sort`, `order`, `page`, `limit`)
  - `POST /libraries/{id}/books/upload` (multipart file upload + optional `folder_id`)
  - `GET /books/{id}`, `PATCH /books/{id}`, `DELETE /books/{id}`
  - `POST /libraries/{id}/books/bulk` (`book_ids`, `action`: `move` | `copy` | `favorite` | `unfavorite` | `send` | `convert` | `delete`, plus action params such as `folder_id`, `target_library_id`, `kindle_target_id`)
  - `POST /books/{id}/copy` (`target_library_id`, optional `target_folder_id`)
  - `PUT /books/{id}/cover` (file upload or image URL)
  - `GET /books/{id}/files/epub`, `GET /books/{id}/files/original`, `GET /books/{id}/files/cover`
- **Conversion & Enrichment:**
  - `POST /books/{id}/convert` (`mode`: `auto` | `calibre` | `ai_structured` | `ai_agentic`, optional `model` override, optional `time_limit_minutes` for agentic) → `202` with the queued job; `409` while a conversion of the same file is queued/running, `422` when the mode does not fit the format (Calibre: MOBI/AZW3/FB2/DOCX/RTF/TXT; AI: PDF)
  - `POST /books/{id}/enrich` (fetch candidates or auto-apply)
  - `POST /books/{id}/enrich/apply` (apply selected candidate + write back to EPUB)
- **Kindle & Delivery:**
  - `GET /kindle-targets`, `POST /kindle-targets`, `PATCH /kindle-targets/{id}`, `DELETE /kindle-targets/{id}`
  - `POST /books/{id}/send` (`kindle_target_id`, optional `compress_if_needed`)
  - `GET /books/{id}/send-logs`
- **Jobs:** `GET /jobs` (query: `status` (repeatable), `book_id`, `limit`, `offset`; returns `items`, `total`, `active`; running first, then queued in queue order, then newest; each item carries `title`, `format`, `book_ids`), `GET /jobs/{id}` (adds `log_text`), `POST /jobs/{id}/retry`, `POST /jobs/{id}/cancel`
- **Settings:** `GET /settings`, `PATCH /settings`, `POST /settings/test-smtp`, `POST /settings/test-ai`. Currently `{"ai": {"text": {...}, "vision": {...}}}`; each profile returns `base_url`, `model`, `api_key_set`, `api_key_hint`, `configured`. In `PATCH`, an omitted field is kept and `null`/`""` clears it.

---

## 6. Repository Layout

```text
alexandria/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers (/api/v1)
│   │   ├── core/           # config, crypto/secrets, db, logging
│   │   ├── models/         # SQLAlchemy ORM models
│   │   ├── schemas/        # Pydantic request/response schemas
│   │   ├── services/
│   │   │   ├── storage.py      # Content-addressed file management
│   │   │   ├── sanitizer.py    # EPUB UTF-8 & Kindle sanitizer + metadata write-back
│   │   │   ├── converter/      # Calibre, AI structured PDF, AI agentic rescue
│   │   │   ├── metadata/       # Embedded, BN API, Lubimyczytać, Google Books, Open Library
│   │   │   ├── kindle.py       # SMTP sender, size check, image compression
│   │   │   └── worker.py       # SQLite job queue runner
│   │   └── main.py
│   ├── alembic/            # DB migrations
│   ├── tests/
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── api/            # Typed API client
│   │   ├── components/     # UI components, UploadDropzone, FolderTree, EpubReader
│   │   ├── stores/         # Pinia stores (library, books, jobs, settings)
│   │   ├── views/          # LibraryView, BookDetailView, ReaderView, JobsView, SettingsView
│   │   └── main.ts
│   ├── package.json
│   └── vite.config.ts
├── Dockerfile
├── docker-compose.yml
├── SPEC.md
└── AGENTS.md
```

---

## 7. Implementation Milestones

1. **Milestone 1 — Foundation:** Repo scaffold, FastAPI + SQLite/Alembic + Vue 3/Vite + Docker setup; libraries, nested folders, upload with SHA-256 dedupe, favorites, sorting, FTS5 search, copy-to-library.
2. **Milestone 2 — Conversion Engine:** SQLite job queue worker, Calibre CLI integration, EPUB UTF-8/Kindle sanitizer, BYOK AI structured PDF→EPUB converter (text + vision), agentic rescue mode.
3. **Milestone 3 — Metadata & Covers:** Embedded extraction, filename/LLM cleanup, Biblioteka Narodowa + Lubimyczytać + Google Books/Open Library providers, cover management, EPUB metadata write-back.
4. **Milestone 4 — Reader & Send to Kindle:** Embedded `epubjs` reader (+ original PDF toggle), SMTP sender with Gmail preset, image compression for oversized EPUBs, multi-target management, send history logs.
5. **Milestone 5 — Operational Polish:** Watched inbox folders, optional single-user auth, SMTP/AI connection test endpoints, container healthcheck.
