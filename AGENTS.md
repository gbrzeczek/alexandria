# AGENTS.md

Instructions for coding agents working in the **Alexandria** repository.

## Project Context

Alexandria is a self-hosted, single-operator, multi-library ebook manager (FastAPI + SQLite + Vue 3 in a single Docker container). Read [SPEC.md](./SPEC.md) before designing or implementing features.

## Tech Stack

- **Backend (`backend/`):** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, SQLite (WAL + FTS5), `pymupdf` (pinned `<2`: 2.x hard-depends on onnxruntime/numpy we don't use; import it as `pymupdf`, not `fitz`), `pdfplumber`, `ebooklib`, `lxml`, `beautifulsoup4`, `Pillow`, `httpx`, `openai`, `cryptography` (Fernet), Calibre CLI (`ebook-convert`).
- **Frontend (`frontend/`):** Vue 3 (`<script setup lang="ts">`), TypeScript (strict), Vite, Pinia, Vue Router, Tailwind CSS, `epubjs`.
- **Container:** Multi-stage `Dockerfile` + `docker-compose.yml` mounting persistent `/data`.

## Architectural Invariants (Do Not Violate)

1. **Originals are immutable:** Never modify, overwrite, or delete `original.<ext>` during conversion, sanitization, or metadata write-back. All derived outputs go to `book.epub` / `cover.webp`.
2. **Asset deduplication vs. library isolation:** Physical files live in `book_assets` keyed by `original_sha256` under `/data/files/<sha256>/`. Library-specific state (folders, metadata edits, favorites, send logs) lives in `books` scoped by `library_id`. Never delete an asset on disk while another `books` row still references it.
3. **EPUB UTF-8 & Kindle safety:** Always pass generated or modified EPUBs through the EPUB sanitizer so all XHTML spine documents declare UTF-8 (`<?xml version="1.0" encoding="utf-8"?>` and `<meta charset="utf-8"/>`). Polish diacritics (`ą ć ę ł ń ó ś ź ż`) must round-trip cleanly without mojibake.
4. **Bounded background execution:** Never run conversions, external scraping/API enrichment, or SMTP delivery synchronously inside FastAPI request handlers. Enqueue work in the SQLite `jobs` table and execute via the bounded worker (default concurrency = 1).
5. **Sandboxed agentic PDF conversion:** Agentic rescue scripts must run in a subprocess with an isolated temporary working directory, strict wall-clock timeout, bounded iteration/token budget, and no writes outside the temp directory.
6. **Provider-agnostic BYOK AI:** Use standard OpenAI-compatible client configuration (`base_url`, `api_key`, `model`) so prepaid providers (DeepSeek, OpenRouter, Gemini, OpenAI, etc.) work without provider lock-in. Keep Text and Vision model configs separable.
7. **Secrets handling:** Never hardcode, log, or return raw secrets (SMTP passwords, AI API keys). Encrypt secrets at rest in SQLite `settings` and mask them in API responses.
8. **External metadata politeness:** Cache external lookups (Biblioteka Narodowa, Google Books, Open Library) and respect rate limits and timeouts so enrichment failures degrade gracefully.

## Coding Conventions

### Backend (`backend/`)
- Use Python type annotations everywhere; validate all API payloads with Pydantic v2 schemas.
- Keep route handlers thin — put business logic in `backend/app/services/`.
- Use Alembic migrations for all schema changes (never rely on `create_all` in production paths).
- Run `ruff` (lint + format) and `pytest` after backend changes.
- Write unit tests for parsers, EPUB sanitization (including Polish diacritics), deduplication, and job queue transitions; mock external HTTP, SMTP, and LLM calls in tests.
- Background work: add a handler (`run`, `on_enqueue`, `finalize`) and register it on `app.state.worker` in `main.py`; enqueue with `services.jobs.enqueue` inside the request's transaction, commit, then `worker.wake()`. Handlers report through the job context (`log`, `progress`, `check()` between steps) and raise `JobError` for operator-facing failures.
- Tests run with `worker_concurrency=0`; run queued jobs synchronously with `worker.drain()`. LLM access goes through `services/converter/llm.ChatClient`; tests swap `app.state.convert_handler.llm_factory` for `tests/fakes.FakeFactory`. Build EPUB fixtures with `tests/epubs.make_epub`.
- Metadata (SPEC §3.4): a provider implements `search(http, query, limit)` in `services/metadata/providers/` and is listed in `PROVIDERS` / `DEFAULT_ENABLED`; all its HTTP goes through `metadata.http.PoliteClient` (cache, per-provider spacing, timeouts; raise nothing but `ProviderUnavailable`). Automatic steps change book fields only through `metadata.fields.apply_auto` with a source (`filename`, `ai`, `provider:<name>`, `embedded`) so operator edits (`user`, `applied:…`) are never overwritten; covers through `covers.install` after `covers.can_replace`. Anything that rewrites `book.epub` goes through `metadata.writeback.write_back` (sanitizer included) under `asset_lock`.
- Send to Kindle (SPEC §3.7): request handlers call `services.sending.enqueue_send` (pre-flight checks only); the `send` job writes the sending book's metadata into a temporary copy with `write_back`, never into `book.epub`. SMTP goes through `services.kindle.deliver` with `SendHandler.smtp_factory`; tests replace it with a fake (`tests/test_send.FakeSMTP`) and never open a socket. For manual checks, run a local fake SMTP server (e.g. `aiosmtpd`) and never send real mail.
- Auth & connection tests (SPEC §3.8, §5): `services/auth.py` hashes passwords with `scrypt` (encrypted in `settings`) and signs `HttpOnly`/`SameSite=Lax` session cookies via `SecretBox.derive_key`; `api/router.py` guards all protected `/api/v1/*` routes via `Depends(auth.require_auth)`. `POST /settings/test-smtp` and `POST /settings/test-ai` reuse `send_handler.smtp_factory` and `convert_handler.llm_factory` and scrub secrets from any error output. Reading progress (`PUT /books/{id}/progress`) updates `books.reading_progress` and `books.reading_cfi` directly without queueing EPUB write-back or FTS reindexing.
- Discover (SPEC §3.10): a source lives in `services/discover/sources/` and is listed in `SOURCES`; it never searches remotely: `sync` returns the whole catalogue (or `None` entries when unchanged) for `catalog.store`, and search reads only `discover_entries`/`discover_fts`. All its HTTP goes through `PoliteClient` (`download()` for files and catalogues, never cached; `get()` for small JSON). Public-domain and freely licensed catalogues only; OPDS sources keep only free acquisition links (never buy/borrow), and logins are not supported yet. `fetch` and `catalog_sync` run on `app.state.fetch_worker`; enqueue them with that lane and `wake()` it. Downloads become books only through `books.ingest_staged` with a `Seed`. Tests mock sources with `tests/test_discover.Site` and the fixtures in `tests/fixtures/discover/`; tests run `fetch_concurrency=0` and drain `app.state.fetch_worker`.
- Web clips (SPEC §3.11): `POST /clips` only validates, normalises the link (`clips.urls.normalize_url`) and checks for a repeat; the `clip` job runs on `app.state.fetch_worker` and adds the article through `books.ingest_staged` with a `Seed` (`provider:web`, `source_ref = web:<canonical URL>`). All page and image HTTP goes through `PoliteClient` (`download` for the page, `get_image` with the page as `Referer`). The book is built from the page's own nodes: anything that chooses content (readability, then the Text model in `clips.ai_select`) picks numbered blocks from `clips.blocks.segment` and never writes article text; the model's answer is validated and any doubt falls back to readability. Tests serve pages from `tests/fixtures/clips/` with `tests/test_discover.Site`, drain the fetch lane, and swap `app.state.clip_handler.llm_factory` for `tests/fakes.FakeFactory`.
- Telemetry (`core/telemetry.py`): off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Requests, their queries, outgoing HTTP and jobs are traced without further code; log with `logging.getLogger("alexandria.<area>")` and it arrives in the trace. Never put secrets or a query's values into a span or a log message.
- Tests never reach the network: `conftest` installs a transport that fails on any request and sets `enrich_on_upload=False`. Mock providers with `tests.conftest.use_transport(app, httpx.MockTransport(...))`; MOBI/FB2/PDF/image fixtures live in `tests/books.py`.

### Frontend (`frontend/`)
- Use Vue 3 Composition API with `<script setup lang="ts">` and strict TypeScript types.
- Centralize HTTP calls in `frontend/src/api/` with shared TypeScript interfaces matching backend schemas.
- Run typecheck (`vue-tsc --noEmit`), build (`npm run build`), and tests after frontend changes.
- PWA (SPEC §3.9): the app must stay usable installed on an iPhone. Fixed or full-screen UI pads itself with `--safe-top/right/bottom/left`; use `dvh`, not `vh`, for viewport heights; don't hide controls behind `:hover` without a `hover: none` fallback. The service worker (`pwa/sw.js`) never intercepts `/api/`; it only exists in production builds, so check PWA behaviour against `npm run build` served by the backend, not the dev server. Icons and iOS launch screens are generated, not hand-edited: change `pwa/generate-images.cjs` or `pwa/splash-devices.json` and run `node pwa/generate-images.cjs`. Offline reading lives in the app, not the service worker: `stores/offline.ts` (books saved on open, queued reading positions) over `lib/offlineDb.ts` (IndexedDB); stores fall back to it only on an `OfflineError` (`api/client.apiFetch` reports connectivity), and reading positions go through `offline.recordProgress`, never straight to `booksApi.setProgress`.

## Standard Commands

```bash
# Backend: lint, format check, tests (uv manages Python 3.12 and the venv)
cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest

# Backend dev server on :8000 (runs Alembic migrations on startup; data in backend/data)
cd backend && uv run uvicorn app.main:app --reload --port 8000

# New migration after changing app/models
cd backend && uv run alembic revision --autogenerate -m "describe change"

# Demo data for local UI work (never against a real library)
cd backend && uv run python -m scripts.seed_demo --count 260

# Frontend: typecheck, unit tests, production build
cd frontend && npm run typecheck && npm test && npm run build

# Frontend dev server on :5173 (proxies /api to :8000; ALEXANDRIA_API_URL overrides the target)
cd frontend && npm run dev

# Docker
docker compose build && docker compose up
```

## Working Guidelines

- Follow the milestone order in `SPEC.md` unless instructed otherwise.
- Keep commits focused and atomic; do not commit `.env`, SQLite databases, or `/data` files.
- When updating the schema, API surface, or architectural conventions, keep `SPEC.md` and `AGENTS.md` in sync.
