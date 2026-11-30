# Design: Library health — finding and fixing what's incomplete

Status: **proposal**, not implemented. When it is built, the settled behaviour moves into
`SPEC.md` (a new §3.11, plus §5) and that text wins where the two differ.

## 1. Goal

Problems in a library are spread across the app today: a failed conversion shows as a red marker
on one cover and under Jobs › Needs attention, a missing cover is only visible by scrolling, a
title still guessed from the file name looks like any other title, and nothing reports a file that
went missing from `/data`. With a few hundred books, nobody finds these by hand.

**Library health** is one page per library listing what needs attention, with a count per issue,
a link to exactly those books in the normal grid, and a one-click fix that reuses the existing
bulk actions.

**Non-goals.** No new automatic fixing: every fix is an operator action that queues the same jobs
as today. No duplicate detection (different files of the same work); that is a separate proposal,
and the page can link to it later. No scoring or "health percentage".

## 2. User flow

1. Sidebar → the library's **Health** item (next to Trash, below the folder tree, with a small badge only for
   **problems**, §3.1). Route `/l/:slug/health`.
2. The page lists the checks that have hits, grouped by severity, each as a row:
   "**14 books** have no cover · Find metadata · Show". Checks with no hits are collapsed under
   "All clear (6)".
3. **Show** opens the library grid filtered to those books (`?issue=no_cover`), with the usual
   selection bar, so the operator can fix a few by hand or select all.
4. **The fix button** runs the matching bulk action on all of them (after a short confirm stating
   what will be queued: "Queue metadata lookups for 14 books?"). The counts update as jobs finish.
5. A **Storage** section (app-wide, it covers every library) shows the result of the last disk
   check, "Checked 2 hours ago · Check now", and its findings.

## 3. Checks

### 3.1 Severities

- **Problem**: something is broken or lost; it counts toward the sidebar badge.
- **Incomplete**: metadata or covers are missing; listed, but no badge, so a library of scanned
  PDFs doesn't nag forever.
- **Info**: worth knowing, often fine (shown collapsed).

### 3.2 Library checks (SQL, live books only, computed per request)

| id | Severity | Condition | Fix |
|---|---|---|---|
| `conversion_failed` | Problem | `conversion_status = 'failed'` | **Reconvert** (bulk `convert`, mode `auto`); a link to Jobs for the logs |
| `conversion_stuck` | Problem | `conversion_status IN ('pending','queued')` and no queued/running `convert` job for the asset | **Convert** (bulk `convert`) |
| `send_failed` | Problem | the latest attempt to some Kindle is `failed` and no later `sent` to it (`sending.badges` already computes this) | **Show** only; retry per book from the book page (the send dialog decides the Kindle) |
| `no_cover` | Incomplete | `book_assets.cover_path IS NULL` | **Find metadata** (bulk `enrich`) |
| `generated_cover` | Incomplete | `cover_source = 'generated'` (page 1 of a PDF) | **Find metadata** |
| `title_from_filename` | Incomplete | `metadata_sources.title = 'filename'` | **Find metadata** |
| `no_author` | Incomplete | `author IS NULL OR author = ''` | **Find metadata** |
| `no_language` | Incomplete | `language IS NULL` | **Find metadata** |
| `never_enriched` | Incomplete | `enriched_at IS NULL` and not converting | **Find metadata** |
| `no_isbn` | Info | `isbn IS NULL` | **Show** only (public-domain books often have none) |
| `over_kindle_limit` | Info | `epub_size_bytes > kindle.size_limit_mb` | **Show** only; says sending will need "Shrink images" |
| `series_gap` | Info | a series in this library with a missing whole-number index between its lowest and highest (`1, 2, 4`) | **Show** only, the row names the series and the missing numbers |

Checks that overlap (`no_author` is usually also `never_enriched`) are listed separately; the
fixes are the same bulk action and queuing a lookup twice is already prevented (`409` while one
runs, a queued manual lookup is replaced).

Each check lives in `services/health.py` as a small object with `id`, `severity`, `label`, a
`where(stmt)` function adding its condition to a `Book` select, and an optional `fix` naming a
bulk action. The same `where` serves the count and the `?issue=` grid filter, so the number on
the page always matches the books the grid shows. All conditions use columns already in
`books`/`book_assets`; for 10k books the dozen `COUNT`s stay in the tens of milliseconds, so they
run in the request with no caching.

### 3.3 Storage checks (disk, app-wide, run as a job)

Walking `/data/files/` touches every asset directory, so it is a `health_scan` job on the main
worker (invariant 4), queued by **Check now** and once a day by the hourly maintenance scheduler (the generalized Discover scheduler, see `trash.md` §4). Its
`result_json` holds the findings and the page shows the latest one.

| id | Severity | Condition | Fix |
|---|---|---|---|
| `original_missing` | Problem | `original.<ext>` absent for an asset row | none possible; **Show** lists the books (the operator can re-upload: dedupe by SHA-256 puts the file back in place) |
| `epub_missing` | Problem | `epub_ready` but `book.epub` absent or not a ZIP | **Reconvert**, which rebuilds from the original |
| `cover_missing` | Incomplete | `cover_path` set but the file absent | the scan clears the asset's cover fields (`covers.remove`), so it shows up under `no_cover` |
| `orphan_files` | Info | a directory under `/data/files/` with no `book_assets` row (left by a crash after the commit in `delete_books`) | **Remove** (frees X MB), a `health_clean` job |
| `stale_tmp` | Info | job work directories under `<data>/tmp/` older than a day with no running job | **Remove**, same job |

The scan only reads, apart from clearing dangling cover fields. Removing anything is the separate
`health_clean` job, which re-checks each directory at removal time (an asset row may have appeared
since the scan) and holds `asset_lock`. It never touches a directory that a `books` row references,
in Trash or not (invariant 2), and never touches `original.<ext>` of a referenced asset (invariant 1).

## 4. Data model

No new tables. Storage findings live in the latest `health_scan` job's `result_json`
(`{scanned_at, assets_checked, findings: {id: {count, bytes, asset_ids[:200]}}}`). The scheduler
reads the last scan time from `jobs`.

Possible later addition (§8, question 2): `health_ignores (book_id, check_id)` to silence a check
for one book.

## 5. API (`/api/v1`)

- `GET /libraries/{id}/health` → `{checks: [{id, severity, label, count, fix}], problems,
  storage: {scanned_at, job_id, running, findings: [{id, severity, label, count, bytes, fix}]}}`.
  `problems` is the badge count (library Problem checks + storage Problems in this library).
- `GET /libraries/{id}/books?issue=<check id>`: the existing listing narrowed by the check's
  condition (combinable with the other filters); `422` for an unknown or storage-only id.
  `original_missing` / `epub_missing` filter by the asset ids from the last scan.
- `POST /health/scan` → `202` with the `health_scan` job (`409` while one runs).
- `POST /health/clean` (`findings`: `orphan_files` and/or `stale_tmp`) → `202` with the
  `health_clean` job.
- Fixes need no new endpoint: the page calls `POST /libraries/{id}/books/bulk` with the ids from
  the `issue` listing (paged through; bulk accepts up to 10,000 ids) and the check's action.

## 6. Frontend

- `HealthView.vue` at `/l/:slug/health`: rows grouped Problem / Incomplete / Info, each with
  count, label, ⓘ tooltip explaining the condition (per §3.9's helper-text rule), **Show** and the
  fix button; then the Storage section. The view refetches when jobs it queued finish (the jobs
  store already polls).
- `LibraryView`: reads `issue` from the query string, shows a removable chip "No cover ×" above the
  grid, and passes it to the listing.
- Selection bar: add **Convert** (the API supports bulk `convert`; the bar doesn't offer it yet).
  Health's Reconvert needs it anyway.
- Sidebar: **Health** item per library with the Problem badge (hidden at 0), fetched alongside the
  library counts.
- API client: `api/health.ts` with types matching the schemas.

## 7. Testing

- Each library check: a fixture library with one matching and one non-matching book. The count and
  `?issue=` listing agree; trashed books (if Trash exists) and other libraries are excluded.
- `conversion_stuck` ignores assets with a queued/running `convert`.
- `send_failed` clears once a later send to the same Kindle succeeds.
- `series_gap` reports `1, 2, 4` and not `1, 2, 2.5, 3`.
- Scan: missing original, missing/corrupt EPUB, dangling cover (cleared), orphan directory, stale
  tmp; the scan writes nothing else.
- Clean: removes orphans and stale tmp; skips a directory that gained an asset row between scan and
  clean; never removes a referenced asset.
- Bulk fixes go through existing actions (enrich, convert); `worker.drain()` then moves books out
  of the check.

## 8. Open questions

1. **Per-library or global page?** Proposed: per library (metadata is per library), with Storage
   shared and shown on every library's page. A global summary could later go on Home.
2. **Ignoring a check per book** ("this book has no ISBN and that's fine"). Useful for `no_isbn`,
   `generated_cover` on scans without a published edition, and `series_gap`. Proposed for a second
   step, as `health_ignores`, if the Incomplete lists prove noisy.
3. **Daily scan cost** on a large `/data` on a slow disk: one `stat` per file, three per asset.
   Probably fine; make the interval a setting if not.
