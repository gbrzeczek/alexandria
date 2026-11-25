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
- **Packaging:** Multi-stage `Dockerfile` (Node stage builds Vue SPA → Python + Calibre CLI runtime serves API, static SPA, and in-process background job worker) + `docker-compose.yml`.
- **Persistence:** Single mounted volume `/data`:
  - `/data/alexandria.db` — SQLite database
  - `/data/files/<sha256>/` — content-addressed assets (`original.<ext>`, `book.epub`, `cover.webp`)

---

## 3. Functional Specification

### 3.1 Multi-Library Support
- `libraries` is a first-class entity with a quick switcher in the UI.
- Each library maintains its own:
  - Nested folder hierarchy
  - Book entries (metadata overrides, favorites, reading status, reading position)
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
- Runs asynchronously via a persistent SQLite-backed job queue (`jobs` table) with bounded worker concurrency (default: 1 worker, configurable via env var).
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
     - **Mode B — Agentic Rescue (manual trigger):**
       - For complex PDFs where Mode A produces poor output.
       - LLM inspects sample pages/layout diagnostics, generates a tailored Python extraction script, executes it inside a constrained subprocess (isolated temp working dir, hard timeout, strict iteration/token cap, preinstalled `pymupdf`, `pdfplumber`, `beautifulsoup4`, `ebooklib`, `Pillow`), inspects validation results, and produces `book.epub`.
- UI displays real-time job progress/logs and allows re-triggering conversion from `original.<ext>` with a selected mode/model.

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
- **Favorites & status:** Per-book `is_favorite` boolean and `reading_status` (`unread`, `reading`, `finished`).
- **Sorting:** Date added (`created_at`), title, author, publication year, and last sent date.
- **Filtering:** By folder, favorites only, format, conversion status, reading status, sent/unsent.
- **Search:** SQLite FTS5 index over `title`, `author`, `series`, `isbn`, `original_filename`, and `notes`.

### 3.6 In-App EPUB Reader
- Built into the Vue frontend (`epubjs`) to inspect converted EPUBs directly in the browser.
- Features:
  - Table of contents drawer
  - Paginated and scrolled reading modes
  - Adjustable font size and Light / Sepia / Dark themes
  - Persistent reading position (`reading_cfi`) saved per book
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
- Settings stored in SQLite `settings` table; secrets (`smtp_password`, AI API keys) encrypted at rest via Fernet using `ALEXANDRIA_SECRET_KEY` (auto-generated into `/data/.secret_key` if not provided via env var). Secrets are always masked in API responses.
- **Opt-in single-operator auth (first-run setup):**
  - On first launch, a setup screen lets the operator either **enable password auth** (set a single password, stored hashed with `argon2`/`scrypt` in SQLite) or explicitly choose **no authentication** (for private Tailscale/LAN-only deployments). Can be changed later in Settings or overridden via `ALEXANDRIA_AUTH_MODE` (`password` | `none`).
  - When enabled: `POST /api/v1/auth/login` sets an `HttpOnly`, `SameSite=Lax` signed session cookie (30-day TTL) with IP rate-limiting on login attempts. All `/api/v1/*` routes except `/health`, `/auth/status`, `/auth/setup`, and `/auth/login` require a valid session.

---

## 4. Data Model (SQLite)

| Table | Key Columns | Notes |
|---|---|---|
| `libraries` | `id`, `name`, `slug` (UNIQUE), `default_kindle_target_id`, `inbox_path`, `created_at` | First-class workspace switcher |
| `folders` | `id`, `library_id` (FK), `parent_id` (FK self, nullable), `name`, `created_at` | Unique `(library_id, parent_id, name)` |
| `book_assets` | `id`, `original_sha256` (UNIQUE), `original_filename`, `original_format`, `original_size_bytes`, `epub_ready`, `epub_size_bytes`, `cover_path`, `created_at` | Content-addressed files on disk |
| `books` | `id`, `library_id` (FK), `asset_id` (FK), `folder_id` (FK, nullable), `title`, `author`, `series`, `series_index`, `language`, `isbn`, `published_year`, `description`, `notes`, `is_favorite`, `reading_status`, `reading_cfi`, `conversion_status`, `created_at`, `updated_at` | Unique `(library_id, asset_id)` |
| `books_fts` | Virtual FTS5 table indexing `title`, `author`, `series`, `isbn`, `notes` | Synced via SQLite triggers or service layer |
| `kindle_targets` | `id`, `name`, `email`, `created_at` | Reusable across libraries |
| `send_logs` | `id`, `book_id` (FK), `kindle_target_id` (FK), `sent_at`, `file_size_bytes`, `status`, `error_message` | Tracks all Send-to-Kindle attempts |
| `jobs` | `id`, `type`, `asset_id` (FK, nullable), `book_id` (FK, nullable), `payload_json`, `status`, `progress`, `log_text`, `error_message`, `created_at`, `started_at`, `finished_at` | SQLite-backed worker queue (`convert`, `enrich`, `send`, `compress`) |
| `settings` | `key` (PK), `value_json`, `is_secret`, `updated_at` | SMTP, AI provider profiles, app prefs |

---

## 5. REST API Surface (`/api/v1`)

- **Health & Auth:** `GET /health`, `GET /auth/status`, `POST /auth/setup`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
- **Libraries:** `GET /libraries`, `POST /libraries`, `PATCH /libraries/{id}`, `DELETE /libraries/{id}`
- **Folders:** `GET /libraries/{id}/folders`, `POST /libraries/{id}/folders`, `PATCH /folders/{id}`, `DELETE /folders/{id}`
- **Books:**
  - `GET /libraries/{id}/books` (query: `folder_id`, `q`, `favorite`, `status`, `sort`, `order`, `page`, `limit`)
  - `POST /libraries/{id}/books/upload` (multipart file upload + optional `folder_id`)
  - `GET /books/{id}`, `PATCH /books/{id}`, `DELETE /books/{id}`
  - `POST /books/{id}/copy` (`target_library_id`, optional `target_folder_id`)
  - `PUT /books/{id}/cover` (file upload or image URL)
  - `GET /books/{id}/files/epub`, `GET /books/{id}/files/original`, `GET /books/{id}/files/cover`
- **Conversion & Enrichment:**
  - `POST /books/{id}/convert` (`mode`: `auto` | `calibre` | `ai_structured` | `ai_agentic`, optional model override)
  - `POST /books/{id}/enrich` (fetch candidates or auto-apply)
  - `POST /books/{id}/enrich/apply` (apply selected candidate + write back to EPUB)
- **Kindle & Delivery:**
  - `GET /kindle-targets`, `POST /kindle-targets`, `PATCH /kindle-targets/{id}`, `DELETE /kindle-targets/{id}`
  - `POST /books/{id}/send` (`kindle_target_id`, optional `compress_if_needed`)
  - `GET /books/{id}/send-logs`
- **Jobs:** `GET /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/retry`, `POST /jobs/{id}/cancel`
- **Settings:** `GET /settings`, `PATCH /settings`, `POST /settings/test-smtp`, `POST /settings/test-ai`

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
