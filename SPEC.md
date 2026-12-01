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
- Discover public-domain books in open libraries (Wolne Lektury, Project Gutenberg, OPDS catalogues) and add them in one click.
- Clip web articles into reader-mode EPUBs from a pasted link (the Android share sheet is planned).

Target runtime: single Docker container on modest home-server hardware (e.g., Intel Core i3, 8 GB RAM; no local LLM inference), accessed over Tailscale / private network (with DNS).

---

## 2. Tech Stack & Deployment

- **Backend:** Python 3.12+, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x, Alembic, SQLite (WAL mode + FTS5).
- **Frontend:** Vue 3 (Composition API, `<script setup>`), TypeScript, Vite, Pinia, Vue Router, Tailwind CSS, `epubjs` (in-app EPUB reader).
- **Conversion & Media Tooling:**
  - Calibre CLI (`ebook-convert`) for `.mobi`, `.azw3`, `.fb2`, `.docx`, `.rtf`, `.txt`.
  - Python packages: `pymupdf` (`fitz`), `pdfplumber`, `ebooklib`, `lxml`, `beautifulsoup4`, `Pillow`, `httpx`, `openai` (OpenAI-compatible client).
- **Packaging:** Multi-stage `Dockerfile` (Node stage builds Vue SPA → Python + Calibre CLI runtime serves API, static SPA, and in-process background job worker) + `docker-compose.yml`. Calibre is the official self-contained build, pinned by version and SHA-256 per architecture (amd64/arm64) in the `Dockerfile` and run headless with `QT_QPA_PLATFORM=offscreen`; upgrading means bumping the version and both digests. It bundles its own Qt, so it is still most of the image's size (≈2.2 GB total).
- **Runtime configuration (env, `ALEXANDRIA_*`):** `DATA_DIR`, `SECRET_KEY`, `WORKER_CONCURRENCY` (default 1; 0 disables the worker threads and periodic trash cleanup), `JOB_MAX_ATTEMPTS` (default 3), `TRASH_RETENTION_DAYS` (default 14), `CALIBRE_BIN`, `CALIBRE_TIMEOUT_SECONDS` (900), `AI_REQUEST_TIMEOUT_SECONDS` (180), `AI_MAX_TOKENS_PER_JOB` (2,000,000), `AI_TEXT_CHUNK_CHARS` (12,000), `AI_VISION_BATCH_PAGES` (4), `AGENTIC_MAX_ITERATIONS` (6), `AGENTIC_RUN_TIMEOUT_SECONDS` (300), `AGENTIC_DEFAULT_TIME_LIMIT_MINUTES` (20), `ENRICH_ON_UPLOAD` (true; queue an `enrich` job per uploaded book), `METADATA_TIMEOUT_SECONDS` (8), `FETCH_CONCURRENCY` (1; Discover's worker lane, 0 disables its threads and the periodic catalogue refresh), `DISCOVER_SYNC_INTERVAL_DAYS` (7), `AUTH_MODE` (`password` | `none`, optional env override), `SESSION_TTL_DAYS` (30), `AUTH_RATE_LIMIT_MAX` (10), `AUTH_RATE_LIMIT_WINDOW_SECONDS` (300).
- **Persistence:** Single mounted volume `/data`:
  - `/data/alexandria.db` — SQLite database
  - `/data/files/<sha256>/` — content-addressed assets (`original.<ext>`, `book.epub`, `cover.webp`)

---

## 3. Functional Specification

### 3.1 Multi-Library Support
- `libraries` is a first-class entity with a quick switcher in the UI.
- Each library maintains its own:
  - Nested folder hierarchy
  - Book entries (metadata overrides, favorites, reading progress)
  - Default Kindle target(s)
- **Copy to library:** Users can copy a book into another library; the new `books` row references the same underlying `book_assets` row without duplicating files or re-running conversion.

### 3.2 Ingest & Storage
- Supported input formats: `.epub`, `.mobi`, `.azw3`, `.pdf`, `.fb2`, `.docx`, `.rtf`, `.txt`.
- Ingest method:
  - Web UI multi-file drag-and-drop upload into the active library (and optional target folder).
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
- **Pipeline** (the `enrich` job; queued on upload after the conversion, re-runnable with "Find metadata", in bulk from the selection bar):
  1. **Filename cleanup** (at upload, instantly): release tags (`[retail]`, `(ebook PL)`, `v1.0`, shop and site names), brackets, underscores/dots as spaces, format suffixes (`.epub.zip`), `Author - Title`, `Surname, Name - Title`, `Title by Author`, `Series 03 - Title` and `(Series, tom 3)` markers, SHOUTING or all-lowercase names; a short first-name list turns "Sapkowski Andrzej" around.
  2. **Embedded extraction:** title, author(s), language, ISBN, description, publisher, year, series and cover from EPUB OPF (EPUB 2 and 3, Calibre series metas, `belongs-to-collection`, cover via `meta name="cover"`, `cover-image`, the guide or a file name), MOBI/AZW3 EXTH (100/101/103/104/106/201/503/524, PalmDOC text sample), FB2 `<description>` and PDF info (junk such as "Microsoft Word - …" or "Administrator" is dropped; ISBN from the first pages; page 1 rendered as a fallback cover). For converted formats the new `book.epub` is read too. A broken file yields nothing, never a failed job.
  3. **Text-model clean-up** (optional; a Text AI profile and the `ai_cleanup` setting): only when the file has no usable title or author; the model sees the filename, the embedded fields and ~4,000 characters of the opening pages and answers with JSON. Capped at 20,000 tokens per book.
  4. **External lookup** (pluggable, `services/metadata/providers/`): **Biblioteka Narodowa** (`data.bn.org.pl` JSON API, MARC 100/700/245/260/264/020/490/520, CC0, no covers), **Google Books** (volumes API without a key; often rate-limited from shared IPs, which only means fewer candidates) and **Open Library** (`search.json`, covers from `covers.openlibrary.org`). ISBN first, then title + author surname. **Lubimyczytać is not used:** it has no API and its terms (`/informacje-prawne`, §2 ust. 6) forbid automated downloading and bots, even though robots.txt allows the pages.
  5. **Ranking:** title similarity (diacritic-folded, prefix-aware) 62% + author surname match 38%; an ISBN match scores ≥ 0.97; a different language costs 15%. Ties prefer records with a cover, description, ISBN and publisher; identical-looking reprints from one catalogue are collapsed; at most 3 per catalogue. A match is **confident** at ≥ 0.9.
- **Field sources and auto-apply:** every `books` row records where each field came from (`metadata_sources`): `filename` < `ai` < `provider:<name>` < `embedded` < `applied:<name>` (picked by the operator in "Find metadata") < `user` (typed). Automatic steps fill empty fields and replace only lower-ranked sources, so an operator's edit is never overwritten. Uploads and bulk "Find metadata" auto-apply a confident match; without an ISBN match only edition-independent fields (title, author, language, description) and the cover are applied, never ISBN, publisher, year or series. "Find metadata" on one book auto-applies only a record carrying **the book's own ISBN** (not one typed into "Search again") and says so above the comparison; otherwise it lists candidates (stored in the job's `result`) and the operator picks fields. Picks are applied in the request (a DB write); the cover download and EPUB write-back run as jobs.
- **Politeness and caching** (AGENTS.md invariant 8): one HTTP client per process with an identifying User-Agent, per-provider spacing (1 s) shared by all jobs, timeouts (`METADATA_TIMEOUT_SECONDS`, default 8), responses (200 and 404) cached in `metadata_cache` for 30 days (404: 2 days), expired rows purged when a lookup starts. Timeouts, 429, 401/403 and 5xx are not cached and only skip that provider; the job log and `result.providers` say which.
- **Cover handling:** one normalized `cover.webp` per asset: EXIF-rotated, transparency flattened onto parchment, at most 800×1200 px, WebP q84, with its dominant colour (`cover_color`, shown while it loads) and a 12-character content hash (`cover_version`). Sources rank `generated` (rendered PDF page) < `embedded` < `provider` < `applied:<name>` / `upload` / `url`; automatic steps never replace a cover the operator chose. Manual: upload (normalized in the request, ≤ 15 MB) or image URL (downloaded by a `cover` job: http(s) only, image content types, ≤ 15 MB, redirects followed by hand, loopback/private/link-local addresses refused). `GET /books/{id}/files/cover?v=<cover_version>` is served `immutable` for a year; without the matching `v`, `no-cache` with an ETag.
- **EPUB write-back:** title, author(s) (with `file-as`, replacing only `aut` creators), language, description, publisher, year, ISBN (added as an identifier, the package's unique identifier untouched), series (Calibre metas, plus `belongs-to-collection` in EPUB 3) and cover go into `book.epub`'s OPF, then the result goes through the sanitizer and replaces `book.epub` atomically under a per-asset lock. An existing cover image is replaced in place (same file and format, so cover pages keep working); otherwise `alexandria-cover.jpg` is added with `<meta name="cover">` (Kindle) and, in EPUB 3, `cover-image`. Triggers: enrich/apply/cover jobs that changed something, and a `writeback` job queued by `PATCH /books/{id}` when an EPUB-visible field changed (one queued per asset at a time). Conversions embed the book's current metadata and cover into the new EPUB before installing it. `original.<ext>` is never touched.
- **Shared files (decided):** `book.epub` and `cover.webp` belong to the asset, metadata to each library's `books` row. `book.epub` carries the metadata of the book that was written back **last** ("last writer wins"); covers are shared by every library holding the file. In Milestone 4 the send job writes the sending book's metadata into a temporary copy (`metadata.writeback.write_back`), so each library's Kindle gets its own metadata; `book.epub` stays a convenience copy for download and the reader. Per-library covers would need a `books.cover_path`; not planned.

### 3.5 Organization, Search & Sorting
- **Folders:** Nested virtual folder tree per library (`parent_id` self-reference); drag-and-drop or action menu to move books/folders.
- **Favorites:** Per-book `is_favorite` boolean.
- **Reading progress:** Each library book entry stores `reading_progress` (0–1 fraction, nullable) and `reading_cfi` (EPUB CFI position). The in-app reader resumes at the saved CFI and persists progress as you read; book covers display a discrete 3 px oxblood progress bar along the bottom edge whenever `reading_progress > 0`.
- **Sorting:** Date added (`created_at`), title, author, publication year, and last sent date.
- **Grouping (optional view setting):** Group the grid by date added into sections (Today, This week, then one section per month, e.g. "November 2026"). Only available when sorting by date added; grouping is computed client-side from `created_at` in the operator's local time zone, and section headers stay sticky while scrolling.
- **Multi-selection:** Books are selectable for bulk actions:
  - Dragging from the empty space between covers, or Shift+drag anywhere on the grid, draws a marquee (Cmd/Ctrl adds to the current selection) (a Shift+press that doesn't move past 4px is treated as Shift+click); every cover it touches is selected live as the marquee moves (hit-testing against cached cover rects, updated once per animation frame), and the grid auto-scrolls when dragging near the top/bottom edge.
  - Selected covers return to full color with an oxblood ring and a check badge; once anything is selected, the other covers show empty check circles. When grouped by date, each section header offers "Select" for that section.
  - Cmd/Ctrl+click toggles one book, Shift+click selects a range, Cmd/Ctrl+A selects all visible books, Esc clears.
  - Shift+Cmd/Ctrl+drag adds to the existing selection instead of replacing it.
  - While a selection exists, a floating action bar offers: Send to Kindle, Move to folder, Copy to library, Favorite, Find metadata, Delete. Bulk actions are enqueued as jobs where they touch the worker (send, convert, enrich; the API supports `convert`, the bar does not offer it yet). Bulk "Find metadata" auto-applies confident matches only; bulk "Send to Kindle" opens the Send dialog (Kindles, sizes against the limit, optional image shrinking).
- **Filtering:** By folder, favorites only, format, language, tag/series, conversion status, sent/unsent. Filters live behind a filter control, not as top-level chips.
- **Search:** SQLite FTS5 index over `title`, `author`, `series`, `isbn`, `original_filename`, and `notes`.

### 3.6 In-App EPUB Reader
- Built into the Vue frontend (`epubjs`) to inspect converted EPUBs directly in the browser: a full-screen route (`/books/{id}/read`, no sidebar) that loads `GET /books/{id}/files/epub`.
- Features:
  - Table of contents drawer (nested entries, the current chapter marked; the chapter title also sits in the header)
  - Paginated and scrolled reading modes (arrow keys and Page Up/Down turn pages; a horizontal swipe, or a tap or click on the outer quarter of the page or beside it, does too; on phones the arrow buttons give way to the text)
  - Adjustable font size (14–28 px) and Light / Sepia / Dark themes in a settings popover (a press anywhere outside it, the book included, or Escape closes it without turning the page), text set in Literata (self-hosted, loaded into the book's iframe from `/fonts/reader.css`); books' scripts never run: each chapter is stripped of scripts, frames, inline handlers and `javascript:` links before it is rendered and carries a `script-src 'none'` CSP (the iframe itself allows scripts, because WebKit delivers no events to a document that may not run them, which would break gestures on iOS)
  - Quick view toggle to open `original.pdf` (when the original is a PDF) side by side for conversion QA, in the browser's own PDF viewer (`GET /books/{id}/files/original?inline=true`); below ~900 px it replaces the EPUB instead
- Reader preferences (mode, size, theme) persist per browser in `localStorage`; reading position (`reading_progress` and `reading_cfi`) persists on the book entry via `PUT /api/v1/books/{id}/progress`.

### 3.7 Send to Kindle & Delivery History
- **Targets:** Manage multiple named Kindle destinations (`name`, `email` e.g. `user@kindle.com`, unique case-insensitively) on the **Kindle** page (sidebar), which also shows each target's last delivery and the delivery history of every library. Each library may configure a default target (`libraries.default_kindle_target_id`); the first Kindle added becomes the default of every library without one. Removing a Kindle keeps its history (the address is kept on each log) and cancels its queued sends.
- **Transport:** Standard **SMTP** (`host`, `port`, security `starttls` | `ssl` | `none`, `username`, `password`, `from_email`; an empty sender falls back to the username) with a one-click **Gmail App Password** preset (`smtp.gmail.com:587`, STARTTLS) in Settings › Email for Kindle. The password is a Fernet secret (`smtp.password`), masked like the AI keys. Login and recipient errors are reported in plain words, with the password scrubbed. `POST /settings/test-smtp` verifies connectivity, TLS, and credentials without sending mail.
- **Sending** (`POST /books/{id}/send`, bulk `send`, the "Send to Kindle" button, the cover overlay and the selection bar) only queues a `send` job per book and Kindle (one active per pair). The request checks what it can answer at once (a Kindle or the library default, SMTP configured, `book.epub` exists: otherwise "convert it first", and the dialog offers to queue the conversion); bulk send skips books without an EPUB.
- **Pre-flight pipeline** (in the job):
  1. Verify `book.epub` exists.
  2. Write **the sending book's own metadata and cover** into a temporary copy (`metadata.writeback.write_back`), which runs the **EPUB UTF-8 & Kindle sanitizer**:
     - Ensure every XHTML/HTML spine document declares `<?xml version="1.0" encoding="utf-8"?>` and `<meta charset="utf-8"/>`.
     - Validate OPF/NCX/nav structure and UTF-8 encoding (prevents Amazon silent E999 rejections and Polish diacritic mojibake).
     `book.epub` itself is not rewritten by sending (§3.4, "Shared files").
  3. Check the copy against the size limit (Settings, `kindle.size_limit_mb`, default 20 MB raw ≈ 27 MB as MIME). Over the limit the job fails with a clear message unless `compress_if_needed` is set: then JPEG/PNG/WebP images are re-encoded in place (same names and formats) at decreasing sizes (1600 px q82 → 1200 px q72 → 1000 px q62 → 800 px q52) until it fits. The stored EPUB is never changed.
  4. Mail it with `smtplib`: the attachment is named `Author - Title.epub` (NFC, characters mail clients and file systems reject removed, Polish diacritics kept and encoded per RFC 2231), subject = title.
- **Delivery history:** Every attempt that reaches the job is recorded in `send_logs` (`book_id`, `kindle_target_id`, `recipient`, `sent_at`, `file_size_bytes`, `status` `sent` | `failed`, `error_message`, `compressed`, `job_id`): `sent` right after SMTP accepted the message, `failed` when the job fails. A send job requeued after a crash does not mail again once its `sent` log exists. Book summaries carry the latest attempt per Kindle (`sends`); the cover overlay shows the latest successful send, the book page lists every Kindle's latest attempt and the full history (with Retry for failures), and the `last_sent` sort and `sent` filter count `sent` logs only.

### 3.8 Configuration, Secrets & Authentication
- Settings stored in SQLite `settings` table; secrets (`smtp.password`, AI API keys) encrypted at rest via Fernet using `ALEXANDRIA_SECRET_KEY` (any string; a non-Fernet value is stretched with SHA-256; auto-generated into `/data/.secret_key` with mode 0600 if not provided via env var). Secrets are always masked in API responses (`sk-…4f2a`: a short prefix and the last four characters) and never logged; provider error messages are scrubbed of the key. Keys: `ai.text` / `ai.vision` hold `{base_url, model}`, the API key lives in its own secret row (`ai.text.api_key`, `ai.vision.api_key`). A key that no longer decrypts (rotated secret) is reported as unreadable, not returned.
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
- **Covers:** At rest, covers render as an oxblood duotone: a static SVG filter (`#oxblood-duotone` in `index.html`: luminance mapped from deep oxblood shadows through the accent to parchment highlights) applied with CSS `filter: url(#oxblood-duotone)` to `cover.webp`. On hover/focus the cover returns to full color by fading in an unfiltered copy stacked on top (opacity only; never animate `filter` itself), and an ink overlay fades in over the bottom edge with title, author, the latest send and quick actions (read and send once the EPUB is ready, favorite). On touch-only devices (`hover: none`) a quiet caption with title, author and favorite stays on the bottom edge of every cover, a tap opens the book, and a long-press toggles selection. On hybrid devices (touch screen + hover), the first tap reveals the overlay and the second opens the book.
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
- **Installable app (PWA, iOS first):** The SPA installs to the home screen and runs standalone.
  - `public/manifest.webmanifest` (standalone, parchment background and theme colour) plus the `apple-*` tags iOS reads instead of the manifest: `apple-touch-icon` (180 px), web-app-capable, title, `default` status bar. Icons (`public/icons/`: 180, 192, 512 and a maskable 512) are the parchment EB Garamond "A" on oxblood.
  - Launch screens (`public/splash/`): the oxblood "Alexandria" wordmark over a hairline on parchment, one PNG per device size listed in `frontend/pwa/splash-devices.json` (iPhones in portrait, iPads in both orientations); the build writes the matching `apple-touch-startup-image` links into `index.html`. Icons and launch screens are rendered by `node pwa/generate-images.cjs` (Playwright + Chromium) and committed; add new iOS devices to the JSON and rerun it.
  - `viewport-fit=cover`; the insets are `--safe-top/right/bottom/left` (`env(safe-area-inset-*)`). The sidebar and the drawer, the content area, fixed bars and toasts, dialogs and the full-screen reader pad themselves clear of the notch and the home indicator.
  - Touch: no tap highlight or double-tap delay; text fields are at least 16 px on iOS so focusing one never zooms the page; hover-only controls stay visible under `hover: none`. Installed, the document does not rubber-band and long-presses show no link previews (covers use long-press to select).
  - The status bar follows `theme-color`: parchment, or the reader's page colour while reading.
  - Service worker (`frontend/pwa/sw.js`, emitted as `/sw.js` by `vite build` with the bundle's file list and a build version; never in dev): precaches the app shell; navigations go to the network first (bounded wait) and fall back to the shell so the app opens offline; hashed `/assets/` are cache-first; fonts and icons are stale-while-revalidate; `/api/` is never intercepted. A new build replaces the old cache, and a page that is still open loads the new build on its next navigation. The server sends `Cache-Control: no-cache` for `index.html`, `sw.js` and the manifest and `immutable` for `/assets/`.
  - Offline reading: every book opened in the reader is saved on the device (IndexedDB `alexandria-offline`: EPUB, cover, the book's detail and the EPUB's `ETag`), and the install also fetches the fonts and manifest, so the installed app works with no connection. Reopening a saved book online sends `If-None-Match`; `GET /books/{id}/files/epub` answers `304` when it is unchanged, otherwise the new EPUB replaces the saved one. When the server cannot be reached (a failed fetch or a 502/503/504), the app starts from the last auth status, libraries and folders it saw, the library grid lists only the saved books of that library (filtered, searched and sorted on the device), the book page shows the saved details, and the sidebar says "Offline". Reading positions are written to the device first and queued until the server confirms them; the queue is sent when the server answers again (it is probed every 20 s while offline), and a queued position wins over the server's when the book is reopened. The book page shows "On this device" with Remove; Settings → This device shows the total and Remove all. Saving requests persistent storage (`navigator.storage.persist()`).

### 3.10 Discover (Open Libraries)
- **Sources:** public-domain and freely licensed catalogues only, each a module in `services/discover/sources/` (`sync`, `formats`, `downloads`, `cover`, `page_url`). Built in: **Wolne Lektury** (`/api/parent_books/`, about 2,500 top-level works; the poems and chapters of collections are left out because the collections are listed; no ETag, so an unchanged catalogue is recognised by its SHA-256; file links and the full cover from `/api/books/<slug>/` at fetch time, cached a day) and **Project Gutenberg** (the daily `pg_catalog.csv.gz` dump, requested with `If-None-Match`/`If-Modified-Since`; `Text` entries only; Gutenberg asks robots not to crawl its website), plus **OPDS catalogues**: one default, **Ebooks libres et gratuits** (French public-domain texts, about 3,300 books, listed but off), and any the operator adds by address. Unlicensed sources (IRC/XDCC bots, torrents, shadow libraries) and scraping sites without an API or published catalogue are out of scope.
- **Local index:** each catalogue's metadata (no files) is mirrored into `discover_entries` and the diacritic-folded `discover_fts`, so search answers from SQLite in the request and never waits on the network. A `catalog_sync` job downloads and parses the whole catalogue first (a failed or cancelled sync keeps the old index and records `last_error`), upserts by `(source, source_id)`, drops entries that left the catalogue and rebuilds the source's FTS rows in one transaction. Syncs are queued when a never-synced source is enabled, by "Refresh catalogue", and by a scheduler that checks at start-up and hourly for enabled sources older than `DISCOVER_SYNC_INTERVAL_DAYS` (a source whose last attempt was under 6 hours ago is left alone).
- **OPDS catalogues** (`sources/opds.py`, OPDS 1.x Atom): a sync starts at the stored address; from a navigation feed it follows the subsection most likely to list every book (`rel="http://opds-spec.org/sort/new"`, then titles such as All/Latest/Dernières parutions, acquisition feeds first; at most 3 hops), then walks `next` links up to 200 pages / 50,000 books. A larger catalogue is indexed in part and the source marked `partial` ("only the first part of a large catalogue"). Only free downloads count: `acquisition` and `acquisition/open-access` links in a supported format (EPUB, MOBI, AZW3, PDF, FB2, TXT); `buy`, `borrow`, `subscribe`, `sample` and indirect links are ignored and an entry without a free file is left out. Each entry keeps its thumbnail, full-size image (`image_url`, installed as the book's cover), HTML page (`detail_url`, the result's and book's link), ISBN (`dc:identifier`), language, `dcterms:issued` year, categories and rights (`dc:rights` or the link's `dcterms:rights`, else the source's configured `license`). Unchanged catalogues are recognised by the SHA-256 of their pages. Page and file downloads allow 60 s between bytes (slow servers). Catalogues that need a login are not supported (refused when the address carries credentials). Adding queues the first sync, which decides whether the address is a catalogue ("not an OPDS catalogue" otherwise); removing drops its entries (books already added stay). Checked and not included as defaults (November 2026): Standard Ebooks (OPDS for paying patrons only), Feedbooks (its public-domain catalogue is gone), unglue.it (over 100,000 entries at 10 per page, no search), the Internet Archive (mixes lending-only books).
- **Search** (`GET /discover/search`): every word prefix-matches (`zeromski przedwio` finds *Przedwiośnie*); whole-word matches rank first, then BM25 with title and author weighted alike. Filters: source, language. Each result says whether the active library already holds it: by `books.source_ref`, else ISBN, else a title + author-surname score ≥ 0.9 against the library's own FTS. Without a query nothing is listed.
- **Public domain differs by country:** Gutenberg is public domain by US rules. In Poland and the EU a work is protected until 70 years after the author's death, so a Gutenberg result whose author died less than 71 calendar years ago, or whose death year is unknown, carries the note "May still be protected in the EU" (death years are parsed from the catalogue's author dates; translators and illustrators do not count). Wolne Lektury rows say "Public domain or a free licence".
- **Adding** (`POST /discover/fetch`) queues a `fetch` job for the **active library** (and the folder the operator came from); there is no per-Add library picker (use Copy to library). `409` while the same entry is on its way into that library or when the library already holds a copy fetched from the same entry. The job resolves the download addresses, streams each in turn into its work dir (http(s) only, every redirect hop host-checked, `MAX_UPLOAD_BYTES` cap, spaced per source like metadata lookups), and accepts the first that is really a file of that format (EPUB/PDF by signature; text formats must not be an HTML page). The cover is downloaded before the book exists so a conversion embeds it. The file then goes through `books.ingest_staged`, the same path as an upload: SHA-256 dedupe ("Already in this library" → `skipped`), conversion, and (with `ENRICH_ON_UPLOAD`) an `enrich` job **without** external lookups. The catalogue's title, author, language, ISBN and year are applied as `provider:<source>` (above the file name, below the file's embedded metadata and anything the operator chose) and its cover as `provider:<source>`; `books.source_ref` (`gutenberg:1342`) records where the file came from, shown as "From" on the book page with a link back. The job's `result` holds `status`, `book_id`, `existing_book_id`, `format`, `downloaded_from`, and the job gets the new `book_id`/`asset_id`.
- **Worker lane:** `fetch` and `catalog_sync` run on a second `Worker` (`app.state.fetch_worker`, `FETCH_CONCURRENCY`), so downloads never wait behind a long conversion and vice versa. A lane claims, recovers and runs only the job types registered on it; retry/cancel find the right lane through `app.state.lanes`.
- **Gutenberg mirror:** an optional download mirror (`discover_sources.config_json.mirror_url`, absolute http(s) without query, fragment or login, trailing `/` removed; empty = `www.gutenberg.org`). Book files are requested as `<base>/cache/epub/<id>/pg<id>-images-3.epub`, then `pg<id>-images.epub`, `pg<id>.epub` (TXT: `pg<id>.txt`), from the mirror first and then the main site, so a dead or stale mirror never blocks a download; the job log and `downloaded_from` say which host served it. The catalogue always comes from the main site.
- **UI:** a **Discover** page in the sidebar (search field debounced ~120 ms keeping the previous results, language select, a chip per enabled source, "Adds to <library>"; rows with a thumbnail straight from the source (`referrerpolicy=no-referrer`), title, author, source · language, licence/subjects and the EU note behind ⓘ, a format picker (EPUB first) and **Add** → progress → **In library**; failures inline with "Try again"). Settings › Discover: a switch, "Refresh catalogue", "Remove" (OPDS) and a status line (count and last update, a partial-catalogue note, the running download, or the error) per source, the Gutenberg mirror field, and "Add OPDS catalogue…" (address and optional name). Failed downloads and syncs appear under Jobs › Needs attention until a newer attempt.

### 3.11 Web Clips (Milestone 7; 7a built)
Full design: `docs/design/web-clips.md`. Built (7a): the pipeline with readability selection and Add books › From the web. Not built yet: AI selection and Settings › Web clips (7b), the Android share target (7c).
- **Goal:** turn a web article into a reader-mode EPUB in the library: no navigation, ads or "related" lists; figures, footnotes/citations, links, tables and code blocks kept (code character for character).
- **Ways in (all send a URL; the server downloads the page):** **Add books › From the web** on any device (`components/ClipFromWeb.vue`: a URL field with a Paste button that reads the clipboard on tap; every http(s) link in the field is clipped; the dialog's Into select is the destination; rows follow their job (`jobs.watchFast`) with the page title, progress, "Added" → Open, "Already in <library>" with Open and Clip again, failures with their message and Try again; the dialog body scrolls as one column so Done stays on screen), and (7c) on Android the installed PWA's `share_target` (GET → `/share`, the same form with the URL filled in). iOS has no share sheet entry: WebKit does not implement `share_target`, and every iOS browser uses WebKit. Paywalled, logged-in, bot-protected and JavaScript-only pages are out of scope and fail with a clear message. An iOS Shortcut that captures the page from Safari was considered and dropped: iOS-only, and too much setup for the operator.
- **Request:** `POST /clips` only validates the link (http(s), ≤ 2,048 characters, no login in it), normalises it (lowercase host, no default port, fragment or tracking parameters such as `utm_*`, `fbclid`, `gclid`) and checks for a repeat in the library: `books.source_ref = web:<normalised URL>` → `200 exists`, a queued or running `clip` job for it → `200 in_progress`; `again: true` skips the book check. Otherwise it queues a `clip` job on the fetch lane.
- **The `clip` job** (`services/clips/`): download through `PoliteClient.download` (provider `web`, identifying User-Agent, 30 s, `CLIP_MAX_PAGE_MB`, every redirect hop host-checked as for cover URLs; the charset from the header, else the sanitizer's detection) → page metadata (JSON-LD `Article`/`BlogPosting`/…, OpenGraph, `citation_*`, `<meta name=author>`, `<time>`, canonical link; a site suffix is cut from the title) → a repeat of the **canonical** address ends the job as `skipped` → clean-up (scripts, forms, hidden and `aria-hidden` elements, heading anchors, "[edit]" links, copy buttons; video embeds become a "Video: <link>" line; `<noscript>` images replace lazy-load placeholders; MathJax/KaTeX/MathML become their TeX source) → numbered blocks and **readability** (container scoring by paragraph text, commas, class names and link density, plus qualifying siblings; widgets inside the article (share, related, newsletter, comments, navboxes) and short link-heavy lists dropped; notes and figures the kept text links to added back) → the kept blocks copied from the page's own nodes (code blocks keep their exact text without highlighting markup or line numbers, with a language label; line-numbered code tables become one block; attributes reduced; unknown tags unwrapped; the title heading removed) → images (largest `srcset`/lazy candidate, `<picture>` sources Pillow can read, `data:` URIs; declared ≤ 2×2 px skipped; the page as `Referer`, 0.25 s per host, 15 MB each, `CLIP_MAX_IMAGES`, `CLIP_MAX_IMAGE_TOTAL_MB`; JPEG q82 or PNG for transparency or few colours, ≤ 1600 px; icons dropped; failures become "[Image: alt]"; SVG not supported yet) → under 300 characters of text fails with "Couldn't find an article on this page" → EPUB 3 (title page with authors, site, date, full URL and "Clipped on"; the article, split at `<h2>` only over 60,000 characters with in-page links rewritten across parts; a Links page listing each external link once with its full address) through the sanitizer → `books.ingest_staged` with a `Seed` (`provider:web`, `source_ref = web:<canonical URL>`, file name `Site - Title.epub`), then `enrich` without external lookups. Cover: the lead image (or the first kept image ≥ 600 px wide) above the title, else a generated one (title in EB Garamond, site name, oxblood on parchment); source `provider:web` or `generated`.
- **Failures** are worded for the Add books row: "The site refused the download (403)…", "Page not found (404).", "Couldn't reach <host>…", "This link is a PDF, not a web page…", "Couldn't find an article on this page. It may need JavaScript, or a login, to show its text." The book page shows "From <site>" linking to the clipped address.
- **AI selection** (7b; Text profile, optional): the model sees a compact outline (block id, tag, length, link density, readability's choice, ~160-character preview; images' size, alt text and caption) and answers with JSON: block ids/ranges to keep plus missing metadata. It never writes article text, so it cannot paraphrase, damage code or bring in text injected into the page. Implausible answers fall back to readability, which is also the path without AI. One call plus one retry, token-capped.

---

## 4. Data Model (SQLite)

| Table | Key Columns | Notes |
|---|---|---|
| `libraries` | `id`, `name`, `slug` (UNIQUE), `default_kindle_target_id`, `created_at` | First-class workspace switcher |
| `folders` | `id`, `library_id` (FK), `parent_id` (FK self, nullable), `name`, `created_at` | Unique `(library_id, parent_id, name)` |
| `book_assets` | `id`, `original_sha256` (UNIQUE), `original_filename`, `original_format`, `original_size_bytes`, `epub_ready`, `epub_size_bytes`, `cover_path`, `cover_color`, `cover_version`, `cover_source`, `created_at` | Content-addressed files on disk; cover fields per §3.4 |
| `books` | `id`, `library_id` (FK), `asset_id` (FK), `folder_id` (FK, nullable), `source_ref` (nullable, e.g. `gutenberg:1342`, `web:https://example.com/post`), `title`, `author`, `series`, `series_index`, `language`, `isbn`, `published_year`, `publisher`, `description`, `metadata_sources` (JSON `{field: source}`), `enriched_at`, `notes`, `is_favorite`, `reading_progress`, `reading_cfi`, `conversion_status`, `deleted_at` (nullable), `created_at`, `updated_at` | Unique `(library_id, asset_id)`; `conversion_status` ∈ `pending`, `queued`, `converting`, `ready`, `failed`; `deleted_at` marks soft-deleted books kept in Trash for `TRASH_RETENTION_DAYS` (default 14) before automatic permanent cleanup |
| `books_fts` | Virtual FTS5 table (`rowid` = `books.id`) indexing `title`, `author`, `series`, `isbn`, `original_filename`, `notes` | Synced by the service layer; text is diacritic-folded in Python (e.g. `ł`→`l`) before indexing and querying |
| `kindle_targets` | `id`, `name`, `email`, `created_at` | Reusable across libraries; a library points at its default |
| `send_logs` | `id`, `book_id` (FK), `kindle_target_id` (FK, SET NULL), `recipient`, `sent_at`, `file_size_bytes`, `status` (`sent` \| `failed`), `error_message`, `compressed`, `job_id` (FK, SET NULL) | Tracks all Send-to-Kindle attempts (§3.7) |
| `jobs` | `id`, `type`, `asset_id` (FK, nullable, SET NULL), `book_id` (FK, nullable, SET NULL), `payload_json`, `status`, `progress`, `progress_message`, `log_text`, `error_message`, `result_json`, `attempts`, `cancel_requested`, `created_at`, `started_at`, `finished_at` | SQLite-backed worker queue (`convert`, `enrich`, `cover`, `writeback`, `send`; image compression runs inside `send`; `fetch`, `catalog_sync`, `clip` in the fetch lane); statuses `queued`/`running`/`succeeded`/`failed`/`cancelled`; log capped at 256 KB (tail kept); `result_json` holds what the UI needs afterwards (enrich: query, candidates, provider outcomes) |
| `metadata_cache` | `key` (PK, SHA-256 of provider + URL), `provider`, `url`, `status_code`, `body`, `fetched_at`, `expires_at` | Cached provider responses (§3.4) |
| `settings` | `key` (PK), `value_json`, `is_secret`, `updated_at` | SMTP, AI provider profiles, app prefs |
| `discover_sources` | `name` (PK: `wolnelektury`, `gutenberg`, `opds-<host>`), `label`, `kind` (`wolnelektury` \| `gutenberg` \| `opds`), `enabled`, `config_json` (Gutenberg: `mirror_url`; OPDS: `url`, optional `license`), `synced_at`, `etag` (`etag:…`, `modified:…` or `sha256:…`), `entry_count`, `last_error`, `partial` | Built-ins and the default OPDS catalogue seeded by migrations (§3.10) |
| `discover_entries` | `id`, `source` (FK, CASCADE), `source_id`, `title`, `author`, `author_death_year`, `language`, `year`, `isbn`, `subjects`, `license`, `cover_url`, `cover_color`, `image_url`, `formats_json`, `detail_url`, `updated_at` | Unique `(source, source_id)`; catalogue metadata only |
| `discover_fts` | Virtual FTS5 table (`rowid` = `discover_entries.id`) over folded `title`, `author`, `subjects` | Rebuilt per source by `catalog_sync` |

---

## 5. REST API Surface (`/api/v1`)

- **Health & Auth:** `GET /health` (checks SQLite, storage, worker; `503` when degraded), `GET /auth/status`, `POST /auth/setup`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `PATCH /auth/settings` (enable/disable password auth or change password)
- **Libraries:** `GET /libraries`, `POST /libraries`, `PATCH /libraries/{id}`, `DELETE /libraries/{id}`
- **Folders:** `GET /libraries/{id}/folders`, `POST /libraries/{id}/folders`, `PATCH /folders/{id}` (rename and/or move via `parent_id`), `DELETE /folders/{id}` (removes the subtree; books inside move up to the deleted folder's parent)
- **Books:**
  - `GET /libraries/{id}/books` (query: `folder_id`, `include_subfolders` (default true), `q`, `favorite`, `format` (repeatable), `language` (repeatable), `conversion_status`, `sent`, `sort`, `order`, `page`, `limit`)
  - `POST /libraries/{id}/books/upload` (multipart file upload + optional `folder_id`)
  - `GET /books/{id}`, `PATCH /books/{id}`, `PUT /books/{id}/progress` (`progress`, `cfi`), `DELETE /books/{id}` (soft-deletes to Trash; `?permanent=true` purges immediately), `POST /books/{id}/restore`, `GET /libraries/{id}/trash`, `POST /libraries/{id}/trash/empty`
  - `POST /libraries/{id}/books/bulk` (`book_ids`, `action`: `move` | `copy` | `favorite` | `unfavorite` | `send` | `convert` | `enrich` | `delete` | `restore` | `purge`, plus action params such as `folder_id`, `target_library_id`, `kindle_target_id` (default: the library's), `compress_if_needed`; `send` fails the request without SMTP or a Kindle and skips books without an EPUB)
  - `POST /books/{id}/copy` (`target_library_id`, optional `target_folder_id`)
  - `PATCH /books/{id}` marks edited metadata fields as `user` and queues a `writeback` job when an EPUB-visible field changed
  - `PUT /books/{id}/cover`: multipart `file` (normalized at once) or JSON `{"url"}` / form `url` (queues a `cover` job) → `{book, job}`; `422` for non-images, images under 64 px, over 15 MB, or non-http(s) links
  - `GET /books/{id}/files/epub`, `GET /books/{id}/files/original` (`?inline=true` → `Content-Disposition: inline`, for the reader's PDF view), `GET /books/{id}/files/cover` (`?v=<cover_version>` → immutable caching). Book summaries carry `has_cover`, `cover_color`, `cover_version`, `epub_size_bytes`, `last_sent_at` and `sends` (latest attempt per Kindle: `kindle_target_id`, `target_name`, `status`, `sent_at`); details add `publisher`, `metadata_sources`, `enriched_at` and `asset.cover_source`.
- **Conversion & Enrichment:**
  - `POST /books/{id}/convert` (`mode`: `auto` | `calibre` | `ai_structured` | `ai_agentic`, optional `model` override, optional `time_limit_minutes` for agentic) → `202` with the queued job; `409` while a conversion of the same file is queued/running, `422` when the mode does not fit the format (Calibre: MOBI/AZW3/FB2/DOCX/RTF/TXT; AI: PDF)
  - `POST /books/{id}/enrich` (`query` (free text or ISBN, optional), `auto_apply` (default false), `apply_isbn_match` (default false; apply a record carrying the book's own ISBN), `lookup` (default true)) → `202` with the queued job; `409` while a lookup for the book runs (a queued manual lookup is replaced instead). Candidates arrive in `GET /jobs/{id}` → `result.candidates` (`provider`, `provider_label`, `provider_id`, `meta`, `cover_url`, `url`, `score`, `note`); `result.applied` / `applied_label` / `applied_fields` say what was applied automatically.
  - `POST /books/{id}/enrich/apply` (`provider`, `fields` (only the fields to change), optional `cover_url`) → `{book, job}`: fields are applied at once; the job downloads the cover and/or writes back to the EPUB
- **Kindle & Delivery:**
  - `GET /kindle-targets` (each with `default_for` libraries and `last_send`), `POST /kindle-targets`, `PATCH /kindle-targets/{id}`, `DELETE /kindle-targets/{id}`; `409` for a duplicate address. Library defaults: `PATCH /libraries/{id}` `default_kindle_target_id`.
  - `POST /books/{id}/send` (`kindle_target_id` (default: the library's), optional `compress_if_needed`) → `202` with the queued `send` job; `422` without a Kindle, `409` without SMTP, without an EPUB, or while the same book is already on its way to that Kindle
  - `GET /books/{id}/send-logs`, `GET /send-logs` (query: `kindle_target_id`, `limit`, `offset`) → `{items, total}`, newest first; each item carries `book_title`, `library_id`, `target_name` (null once removed), `recipient`
- **Jobs:** `GET /jobs` (query: `status` (repeatable), `book_id`, `limit`, `offset`; returns `items`, `total`, `active`; running first, then queued in queue order, then newest; each item carries `title`, `format`, `book_ids`), `GET /jobs/{id}` (adds `log_text` and `result`), `POST /jobs/{id}/retry`, `POST /jobs/{id}/cancel`
- **Discover:** `GET /discover/sources` (`name`, `label`, `kind`, `enabled`, `synced_at`, `entry_count`, `last_error`, `mirror_url`, `url`, `syncing`, `partial`, `removable`), `POST /discover/sources` (`url`, optional `label`: adds an OPDS catalogue and queues its sync → `201`; `422` for a non-http(s) address or one with a login, `409` when already listed), `DELETE /discover/sources/{name}` (OPDS only → `204`; `422` for built-ins, `409` while it syncs), `PATCH /discover/sources/{name}` (`enabled`; Gutenberg `mirror_url`, `null`/`""` = main site, `422` when invalid; enabling a never-synced source queues its sync), `POST /discover/sources/{name}/sync` → `202` (`409` while one runs), `GET /discover/search` (`q`, `library_id`, `source` (repeatable), `language`, `limit` ≤ 100, `offset`) → `{items, total, pending_sources}`; each item: `id`, `source`, `source_label`, `source_id`, `title`, `author`, `author_death_year`, `language`, `year`, `subjects`, `license`, `cover_url`, `cover_color`, `formats`, `url`, `eu_note`, `in_library_book_id`. `POST /discover/fetch` (`library_id`, `entry_id`, optional `folder_id`, `format`) → `202` with the `fetch` job; `404` unknown library/entry, `422` foreign folder, unsupported format or a disabled source, `409` as in §3.10. Book details carry `source` (`ref`, `label`, `url`) for fetched books.
- **Web clips:** `POST /clips` (`url`, `library_id`, optional `folder_id`, `again`) → `202 {status: "queued", job}`; `200 {status: "exists", book_id}` when the library already holds the article; `200 {status: "in_progress", job}` while the same link is on its way; `404` unknown library; `422` for a link that is not http(s), carries a login or is too long, or a foreign folder. The job's `result`: `status` (`added` | `skipped`), `book_id`, `existing_book_id`, `url`, `title`, `selected_by`, `blocks_total`, `blocks_kept`, `images_kept`, `images_failed`.
- **Settings:** `GET /settings`, `PATCH /settings`, `POST /settings/test-smtp`, `POST /settings/test-ai`. Currently `{"ai": {"text": {...}, "vision": {...}}, "metadata": {"providers": {"bn", "google_books", "open_library": bool}, "lookup_on_upload": bool, "ai_cleanup": bool}, "smtp": {"host", "port", "security", "username", "from_email", "password_set", "password_hint", "configured"}, "kindle": {"size_limit_mb": 20}}`; each AI profile returns `base_url`, `model`, `api_key_set`, `api_key_hint`, `configured`; `PATCH` takes `smtp.password` (never returned). In `PATCH`, an omitted field is kept and `null`/`""` clears it.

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
│   │   ├── assets/fonts/   # EB Garamond (OFL) for generated clip covers
│   │   ├── services/
│   │   │   ├── storage.py      # Content-addressed file management
│   │   │   ├── sanitizer.py    # EPUB UTF-8 & Kindle sanitizer (metadata write-back: metadata/writeback.py)
│   │   │   ├── converter/      # Calibre, AI structured PDF, AI agentic rescue
│   │   │   ├── metadata/       # embedded, filename, inference, http (cache/rate limit), providers/, scoring, writeback
│   │   │   ├── enrichment.py   # enrich / cover / writeback jobs
│   │   │   ├── covers.py       # cover.webp normalization
│   │   │   ├── kindle.py       # SMTP sender, attachment name, image compression
│   │   │   ├── sending.py      # Kindle targets, send logs, the send job
│   │   │   ├── discover/       # open catalogues: sources/, catalog (sync job), search, fetch job
│   │   │   ├── clips/          # web clips: urls, page (download, metadata, clean-up), blocks (readability), assemble, images, cover, epub, the clip job
│   │   │   └── worker.py       # SQLite job queue runner
│   │   └── main.py
│   ├── alembic/            # DB migrations
│   ├── tests/
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── api/            # Typed API client
│   │   ├── components/     # UI components, FolderTree, SendDialog, SendHistory, KindleTargetDialog
│   │   ├── stores/         # Pinia stores (library, books, jobs, settings)
│   │   ├── views/          # LibraryView, BookDetailView, ReaderView, DiscoverView, KindleView, JobsView, SettingsView
│   │   └── main.ts
│   ├── public/             # fonts, icons, iOS launch screens (splash/), manifest.webmanifest
│   ├── pwa/                # service worker template, Vite plugins (sw.js, launch-screen links), image generator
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
3. **Milestone 3 — Metadata & Covers:** Embedded extraction, filename/LLM cleanup, Biblioteka Narodowa + Google Books/Open Library providers (Lubimyczytać dropped: its terms forbid automated access), cover management, EPUB metadata write-back.
4. **Milestone 4 — Reader & Send to Kindle:** Embedded `epubjs` reader (+ original PDF toggle), SMTP sender with Gmail preset, image compression for oversized EPUBs, multi-target management, send history logs.
5. **Milestone 5 — Operational Polish:** Optional single-user auth (first-run setup + Settings), SMTP/AI connection test endpoints, container healthcheck, and reading progress tracking (discrete cover progress bar + reader resume). Watched inbox folders dropped.
6. **Milestone 6 — Discover:** (6a) Wolne Lektury and Project Gutenberg catalogues, local search, fetch into the active library, Gutenberg mirror, Discover lane; (6b) OPDS catalogues with Ebooks libres et gratuits as a default, added and removed in Settings. Design: `docs/design/discover.md`.
7. **Milestone 7 — Web Clips:** (7a, built) `POST /clips`, the `clip` job with readability selection, images, code, references, EPUB and cover, Add books › From the web; (7b) AI block selection, Settings › Web clips; (7c) Android `share_target` and the `/share` route. Design: `docs/design/web-clips.md`.
