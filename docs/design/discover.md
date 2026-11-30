# Design: Discover — finding and fetching public-domain books

Status: **6a and 6b implemented** (Wolne Lektury, Gutenberg, mirror; OPDS catalogues). For 6b the
only default that held up was Ebooks libres et gratuits (seeded, off): Standard Ebooks' OPDS is for
paying patrons, Feedbooks' public-domain catalogue is gone, and unglue.it is too large to mirror at
10 entries per page. Large catalogues are indexed up to 200 pages and marked partial. The
settled behaviour is in `SPEC.md` §3.10, which wins where the two differ. Changes made while
building 6a: Wolne Lektury is indexed from `/api/parent_books/` (top-level works only; its list has
no licence or language field), search ranks whole-word matches first, a repeat Add of a book
fetched from the same entry is refused up front, and the fetch lane defaults to one thread.

## 1. Goal

Today a book can only enter Alexandria by upload (§3.2). **Discover** adds a second way in: search
open libraries of public-domain and freely licensed books from inside the app, and pull a result
straight into the active library. From there it goes through the normal pipeline: SHA-256 dedupe,
conversion, sanitizer, enrichment and covers.

Sources:

| Source | What it is | Default |
|---|---|---|
| **Wolne Lektury** | Polish public-domain literature and CC-licensed translations (Fundacja Nowoczesna Polska) | on |
| **Project Gutenberg** | ~75k public-domain books (US), many languages | on |
| **OPDS catalogues** | Any OPDS feed the operator adds: Standard Ebooks, Feedbooks Public Domain, their own Calibre-Web/Kavita | none added |

**Non-goals.** No unlicensed sources: no IRC/XDCC bots, torrents, Usenet or shadow libraries. No
scraping of sites without an API or a published catalogue (the rule that dropped Lubimyczytać). No
automatic or scheduled downloading of books: every download is one click by the operator.

## 2. User flow

1. Sidebar → **Discover** (new view, `/discover`). A search field, source chips (Wolne Lektury ·
   Gutenberg · each OPDS catalogue), and a language filter (PL / EN / any).
2. Results show up as you type, because they come from a local index (§4). Each row has a cover
   thumbnail, title, author (with life dates when known), language, the formats on offer, the
   source and its licence, and **"In library"** when the same work is already there.
3. **Add** on a row (format picker if there's more than one; we prefer EPUB) queues a `fetch` job.
   The row turns into a progress bar.
4. When the job finishes, the book is in the library like an upload: `conversion_status`,
   enrichment, covers. A toast links to it. Its `metadata_sources` start out as
   `provider:wolnelektury` / `provider:gutenberg` / `provider:opds:<slug>` instead of `filename`,
   because catalogue metadata is better than a guess from the file name.

## 3. Architecture overview

```text
                    ┌────────────── backend/app/services/discover/ ───────────────┐
 GET /discover/search ─► search.py ── local FTS (discover_entries), no network    │
 POST /discover/fetch ─► enqueue `fetch` job ──────────┐                          │
                    │                                  ▼                          │
                    │   fetch lane worker ──► sources/<name>.py (PoliteClient)    │
                    │        │                  ├ wolnelektury                    │
                    │        │ staged file      ├ gutenberg                       │
                    │        ▼                  └ opds                            │
                    │   books.ingest_staged(...)                                  │
                    │   (dedupe → convert job → enrich job)                       │
                    └─────────────────────────────────────────────────────────────┘
 `catalog_sync` job (weekly / on demand) refreshes discover_entries per source
```

Package layout:

```text
services/discover/
  __init__.py        # SOURCES registry, enable flags
  base.py            # Source protocol (sync_catalog, resolve_download), Entry, Offer dataclasses
  catalog.py         # discover_entries upsert + FTS, CatalogSyncHandler
  search.py          # local search + "already in library" matching
  fetch.py           # FetchHandler: resolve → download → stage → ingest
  sources/
    wolnelektury.py
    gutenberg.py
    opds.py
```

### 3.1 Invariants this has to respect

- **Invariant 4 (no network in handlers).** Search hits only the local SQLite index, so it can
  answer in the request. Every network call (catalogue sync, file download) is a job.
- **Invariant 8 (politeness).** All HTTP goes through `metadata.http.PoliteClient`: cache for
  catalogue responses, per-source spacing, timeouts, identifying User-Agent. Gutenberg's robot
  policy says not to crawl the website, so we use its published catalogue dump and single,
  operator-triggered downloads only. Book files are not stored in `metadata_cache`; they're streamed
  to the job's work dir.
- **Invariant 2 (dedupe).** A fetched file goes through the same SHA-256 path as an upload. Adding a
  Gutenberg book that's already in another library reuses the asset.
- **Invariant 1 (originals are immutable).** The downloaded file becomes `original.<ext>` untouched.

### 3.2 A second worker lane

`WORKER_CONCURRENCY` defaults to 1, so a download queued behind a 15-minute PDF conversion would
wait for it, and a slow download would hold up conversions. `Worker._claim` already only claims job
types that have a registered handler, so a second `Worker` instance works as a lane:

- `app.state.worker`: `convert`, `enrich`, `cover`, `writeback`, `send` (as now)
- `app.state.fetch_worker`: `fetch`, `catalog_sync`. `ALEXANDRIA_FETCH_CONCURRENCY` (default 1,
  0 disables).

`recover()` must only touch its own lane's types. It currently requeues all `running` jobs; a small
change is needed there. Tests keep `drain()` for both lanes.

## 4. Catalogues

### 4.1 Why a local index

None of these sources has a search API that is both good and polite to call on every keystroke.
All of them publish a full catalogue cheaply. So we mirror **metadata only** (no files) into a
local table and search it with FTS5. That gives instant, diacritic-folded search, works offline,
and puts zero load on the sources between syncs.

| Source | Catalogue | Size | Files |
|---|---|---|---|
| Wolne Lektury | `GET https://wolnelektury.pl/api/books/` (list: slug, title, author, kind, epoch, genre, thumbnail) and `/api/books/<slug>/` (detail: `epub`, `mobi`, `fb2`, `txt`, `pdf`, `cover`, `authors`, `translators`, licence) | ~7k entries | direct links in the detail |
| Project Gutenberg | `https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz` (daily, ~15 MB unpacked: id, type, title, language, authors with dates, subjects, bookshelves) | ~75k | `<base>/cache/epub/<id>/pg<id>-images-3.epub` (fallback `pg<id>-images.epub`, then `pg<id>.txt`); `<base>` is the mirror (§4.4) |
| OPDS (generic) | Atom feeds: walk the acquisition feeds from the root URL, following `next` links (capped at 200 pages per sync) | varies | `rel="http://opds-spec.org/acquisition"` links (open-access only; `…/acquisition/buy`, `borrow` and `indirect` are skipped) |

The Wolne Lektury list is one request; the detail call (file URLs, licence) is made at fetch time.
Gutenberg is one download; we keep its `ETag`/`Last-Modified` and skip it when nothing changed.
Non-text Gutenberg entries (`Type` ≠ `Text`, e.g. audio) and Wolne Lektury audiobooks are ignored.

The endpoints above were written from documentation and memory, not verified against live
responses. Confirm them (and record fixtures) at the start of the implementation.

**Sync:** a `catalog_sync` job per source, queued on first enable, by "Refresh catalogue" in
Settings, and every `DISCOVER_SYNC_INTERVAL_DAYS`. The periodic run is checked on worker start and
once a day by a timer that only enqueues; no new scheduler is needed. It upserts in batches of 1,000
and drops entries that disappeared from the source, then sets the source's `synced_at`. A failed
sync leaves the old index in place and records `last_error`.

### 4.2 Public domain is not the same everywhere

Gutenberg's "public domain" means *in the USA*. In Poland and the rest of the EU a work is protected
until 70 years after the author's death. For Gutenberg rows we parse the author's death year from
the catalogue (`Prus, Bolesław, 1847-1912`). When the author died less than 70 full years ago, or
the year is unknown, the row gets a muted note behind ⓘ: "Public domain in the US; may still be
protected in the EU". We don't hide these rows, we inform. Wolne Lektury items carry their own
licence (`Domena publiczna`, or e.g. `CC BY-SA 3.0` for modern translations); we store and show it.
OPDS entries show `dc:rights` when the feed has it.

### 4.3 "Already in library"

Matching is cheap and local. Compare `discover_entries.isbn` with `books.isbn`, else a
diacritic-folded title + author surname against the active library (reuse `metadata.scoring`;
≥ 0.9 is a match). We also store `books.source_ref` (e.g. `gutenberg:1342`) on fetch, so the badge
is exact for anything we fetched ourselves.

### 4.4 Gutenberg mirror

The Gutenberg source has an optional **mirror base URL** (`discover_sources.config_json` →
`{"mirror_url": "https://…"}`; empty means `https://www.gutenberg.org`). It's set in Settings ›
Discover with a link to Gutenberg's mirror list behind ⓘ.

- The mirror is used for **book downloads**. It must serve the standard generated-files layout
  (`cache/epub/<id>/…`). The catalogue CSV always comes from the main site: it's one conditional
  request per sync interval, and not every mirror carries the feeds.
- `PATCH` checks that it's an absolute `http(s)` URL with no query or fragment, and strips a
  trailing `/`. Downloads apply the same public-host check as any other fetch.
- The mirror gets its own `PoliteClient` spacing key (`gutenberg-mirror`).
- If the mirror is unreachable or returns 404 for every format, the job logs it and tries the main
  site once, so a stale or dead mirror never blocks a fetch. The job log and `result.downloaded_from`
  say which host served the file.

## 5. Fetch → ingest

`books.ingest` takes a stream from an upload. Factor its body into
`ingest_staged(session, storage, library_id, filename, staged, folder_id, worker, enrich, seed)`:

- `fetch` resolves the download URL (Wolne Lektury detail call; Gutenberg format fallback; OPDS
  acquisition link), streams it with `PoliteClient` into the job's work dir (http(s) only, the same
  public-host check as cover URLs, redirects followed by hand, the upload size cap), stages it with
  `storage.stage`, then calls `ingest_staged`. Dedupe, the "Already in this library" skip, the
  conversion and enrich enqueue all stay in one place.
- The file name is built from the catalogue (`Author - Title.epub`), not taken from the URL.
- `seed` is the source's metadata (title, author, language, year, description, isbn, series,
  publisher). It's applied with `metadata.fields.apply_auto(source="provider:<source>")` instead of
  the filename guess. When the source has a cover URL, it's installed through `covers.install` after
  `covers.can_replace`, so it ranks like a provider cover.
- The job's `result` is `{book_id, status: added | skipped, existing_book_id}`, and the Discover row
  updates from it.
- One active `fetch` per `(library_id, source, source_id)`.

## 6. Data model

New tables (Alembic migration):

| Table | Key columns | Notes |
|---|---|---|
| `discover_sources` | `name` (PK: `wolnelektury`, `gutenberg`, `opds:<slug>`), `label`, `kind` (`wolnelektury` \| `gutenberg` \| `opds`), `enabled`, `config_json` (OPDS: root URL; Gutenberg: `mirror_url`), `synced_at`, `etag`, `entry_count`, `last_error` | One row per configured source; the two built-ins are seeded by the migration |
| `discover_entries` | `id`, `source` (FK, cascade), `source_id` (slug / PG id / OPDS id), `title`, `author`, `author_death_year`, `language`, `year`, `isbn`, `subjects`, `license`, `cover_url`, `formats_json` (`{epub: url, …}` where known up front), `detail_url`, `updated_at` | Unique `(source, source_id)`; metadata only |
| `discover_fts` | FTS5 over folded `title`, `author`, `subjects` (`rowid` = `discover_entries.id`) | Same folding as `books_fts` |

Changes to existing tables:

- `books.source_ref` (nullable text, e.g. `gutenberg:1342`, `wolnelektury:lalka`): where the file
  came from, shown on the book page with a link back to the source.
- `jobs.type` gains `fetch` and `catalog_sync`.

Settings: `discover.sources` is the `discover_sources` table itself (no secrets involved).

## 7. API (`/api/v1`)

- `GET /discover/sources` → sources with `kind`, `enabled`, `synced_at`, `entry_count`, `last_error`
- `PATCH /discover/sources/{name}` (`enabled`, `config`: Gutenberg takes `mirror_url`, where
  `null`/`""` resets it to the main site; `422` for an invalid URL); `POST /discover/sources` (`url`, optional `label`:
  adds an OPDS catalogue and queues its `catalog_sync`; a root that isn't an OPDS feed fails that
  job with a clear message); `DELETE /discover/sources/{name}` (OPDS only; drops its entries)
- `POST /discover/sources/{name}/sync` → `202` with a `catalog_sync` job; `409` while one runs
- `GET /discover/search?q=&source=&language=&library_id=&limit=&offset=` → local results only,
  each with `in_library_book_id`. No network.
- `POST /discover/fetch` (`library_id`, `folder_id?`, `entry_id`, `format?`) → `202` with a `fetch`
  job; `409` while the same entry is already being fetched into that library. The frontend always
  sends the active library; there is no per-Add library picker (use "Copy to library" afterwards).

## 8. Frontend

- `views/DiscoverView.vue` and route `/discover`; sidebar item under the library list.
- `api/discover.ts` and types in `api/types.ts` matching the schemas.
- `stores/discover.ts`: query, source chips, results; fetch jobs tracked through the existing jobs
  store.
- `components/DiscoverResult.vue`: row, format picker, Add → progress → "Open". Uses the existing
  tokens. Licence and EU notes go behind ⓘ tooltips (§3.9 "Helper text").
- Settings › Discover: source toggles, "Refresh catalogue" with the last sync time and entry count,
  the Gutenberg mirror field (placeholder `https://www.gutenberg.org`), "Add OPDS catalogue…".
- Add goes into the **active library** (and the open folder, if the operator came from one).
- Search input is debounced at ~120 ms, the same as the library search.

## 9. Configuration (env)

`ALEXANDRIA_FETCH_CONCURRENCY` (1), `DISCOVER_SYNC_INTERVAL_DAYS` (7).

## 10. Testing

- Sources: recorded fixtures (a trimmed `pg_catalog.csv`, a Wolne Lektury list/detail JSON, an OPDS
  root + paged acquisition feed) served by `httpx.MockTransport` via `use_transport`. No network,
  as now.
- Catalogue: the upsert is idempotent, an unchanged ETag skips the sync, a failed sync keeps the old
  rows, removed entries are dropped, and Polish folding works in `discover_fts`
  ("Bolesław Prus" ↔ "boleslaw prus").
- Fetch: the seed metadata gets the `provider:` source and doesn't overwrite `user` fields; dedupe
  across libraries; the "Already in this library" skip; the Gutenberg format fallback; refused
  private-network redirects; the size cap.
- Mirror: downloads go to the configured host; a mirror 404/timeout falls back to the main site
  once; the catalogue sync ignores the mirror; `PATCH` rejects bad URLs and normalizes the slash.
- EU note: death-year parsing and the 70-year rule on a fixed clock.

## 11. Milestones

1. **6a — Wolne Lektury and Gutenberg:** fetch-lane worker, `ingest_staged` refactor, `discover_*`
   tables, the two sources, local search, the fetch job, Discover view and settings.
2. **6b — OPDS:** the generic OPDS source and "Add OPDS catalogue".

## 12. Decisions

1. Add always goes into the **active library**; no per-Add picker.
2. The Gutenberg source has a configurable **mirror** for downloads, falling back to the main site
   (§4.4).
