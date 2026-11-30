# Design: Discover — finding and fetching books from outside sources

Status: **proposal** (not implemented). Once it lands, fold the settled parts into `SPEC.md`
(a new §3.10, plus the tables, endpoints and settings) and `AGENTS.md`, as usual.

## 1. Goal

Today a book can only enter Alexandria by upload (§3.2). **Discover** adds a second way in: search
outside sources from inside the app and pull a result straight into the active library. From there
it goes through the normal pipeline: SHA-256 dedupe, conversion, sanitizer, enrichment and covers.

Sources, in two separate tiers:

| Tier | Sources | Default |
|---|---|---|
| **Open libraries** (public domain / free licences) | Wolne Lektury, Project Gutenberg, any **OPDS** catalogue (Standard Ebooks, Feedbooks Public Domain, a Calibre-Web/Kavita instance) | on (Wolne Lektury, Gutenberg) |
| **IRC (operator's responsibility)** | IRCHighway `#ebooks`, plus any network/channel that uses the same `@search` / `!bot` convention | **off**, needs an explicit opt-in |

The tiers are kept apart in the code, the settings and the UI, so the app never presents an IRC
result as public domain. See §8.

Non-goals: torrents, Usenet, shadow libraries over HTTP, scraping sites without an API or published
dump (same rule that dropped Lubimyczytać), and automatic or scheduled downloading. Every download
is one click by the operator.

## 2. User flow

1. Sidebar → **Discover** (new view, `/discover`). A search field, source chips (Wolne Lektury ·
   Gutenberg · OPDS name… · IRC), and a language filter (PL / EN / any).
2. Open-library results show up as you type (they come from a local index, §4). Each row has a
   cover thumbnail, title, author (with life dates when known), language, the formats on offer, the
   source and its licence badge, and **"In library"** when the same work is already there.
3. IRC results arrive later (10–60 s). They show up in their own section with a spinner and the
   line "Searching #ebooks…". Rows show the file name, size and bot, with a bot-online dot.
4. **Add** on a row (format picker if there's more than one; we prefer EPUB) queues a `fetch` job.
   The row turns into a progress bar. IRC rows also show "in queue at <bot>, position 3".
5. When the job finishes, the book is in the library like an upload: `conversion_status`,
   enrichment, covers. A toast links to it. Its `metadata_sources` start out as
   `provider:wolnelektury` / `provider:gutenberg` instead of `filename`, because catalogue metadata
   is better than a guess from the file name.

## 3. Architecture overview

```text
                    ┌────────────── backend/app/services/discover/ ───────────────┐
 GET /discover/search ─► search.py ── local FTS (discover_entries) ── open sources │
 POST /discover/irc-searches ─► enqueue `irc_search` job ─────┐                    │
 POST /discover/fetch ─► enqueue `fetch` job ──────────────┐  │                    │
                    │                                      ▼  ▼                    │
                    │   fetch lane worker (own concurrency) ──► sources/<name>.py  │
                    │        │                                    ├ wolnelektury   │
                    │        │ staged file                        ├ gutenberg      │
                    │        ▼                                    ├ opds           │
                    │   books.ingest_staged(...)                  └ irc/ (session, │
                    │   (dedupe → convert job → enrich job)          dcc, parser)  │
                    └─────────────────────────────────────────────────────────────┘
 `catalog_sync` job (weekly / on demand) refreshes discover_entries per source
```

Package layout:

```text
services/discover/
  __init__.py        # SOURCES registry, enable flags
  base.py            # Source protocol, Entry, Offer dataclasses
  catalog.py         # discover_entries upsert + FTS, sync job handler
  search.py          # merged local search + "already in library" matching
  fetch.py           # FetchHandler: download → stage → ingest
  sources/
    wolnelektury.py
    gutenberg.py
    opds.py
  irc/
    session.py       # long-lived connection manager (one per process)
    protocol.py      # minimal IRC line codec, CTCP/DCC parsing
    dcc.py           # DCC SEND receiver (bounded, validated)
    results.py       # parse search-bot result files
```

### 3.1 Invariants this has to respect

- **Invariant 4 (no network in handlers).** Open-library search hits only the local SQLite index,
  so it can answer in the request. Every network call (catalogue sync, file download, IRC search)
  is a job.
- **Invariant 8 (politeness).** HTTP goes through `metadata.http.PoliteClient` (cache, per-source
  spacing, timeouts, User-Agent). Gutenberg's robot policy says not to crawl the website, so we use
  its published catalogue dump and single, operator-triggered downloads only.
- **Invariant 2 (dedupe).** A fetched file goes through the same SHA-256 path as an upload. Adding
  a Gutenberg book that's already in another library reuses the asset.
- **Invariant 1 (originals are immutable).** The downloaded file becomes `original.<ext>` untouched.
  Unzipping (IRC bots often send `.zip`/`.rar`) happens before staging, and the archive itself is
  thrown away.

### 3.2 A second worker lane

`WORKER_CONCURRENCY` defaults to 1, and an IRC download can wait minutes in a bot's queue. If it
ran in the main lane, it would block conversions for that whole time. `Worker._claim` already only
claims job types that have a registered handler, so a second `Worker` instance works as a lane:

- `app.state.worker`: `convert`, `enrich`, `cover`, `writeback`, `send` (as now)
- `app.state.fetch_worker`: `fetch`, `irc_search`, `catalog_sync`.
  `ALEXANDRIA_FETCH_CONCURRENCY` (default 2, 0 disables).

`recover()` must only touch its own lane's types. It currently requeues all `running` jobs; a small
change is needed there. Tests keep `drain()` for both lanes.

## 4. Open libraries

### 4.1 Why a local index

None of these sources has a search API that is both good and polite to call on every keystroke.
All of them publish a full catalogue cheaply. So we mirror **metadata only** (no files) into a
local table and search it with FTS5. That gives instant, diacritic-folded search, works offline,
and puts zero load on the sources between syncs.

| Source | Catalogue | Size | Files |
|---|---|---|---|
| Wolne Lektury | `GET https://wolnelektury.pl/api/books/` (list) and `/api/books/<slug>/` (detail: `epub`, `mobi`, `fb2`, `txt`, `pdf`, `cover`, `authors`, `epochs`, `kinds`, `genres`, `translators`) | ~7k entries | direct links in the detail |
| Project Gutenberg | `https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz` (daily, ~15 MB unpacked: id, type, title, language, authors with dates, subjects, bookshelves) | ~75k | `https://www.gutenberg.org/ebooks/<id>.epub3.images` (fallback `.epub.images`, `.txt.utf-8`) |
| OPDS (generic) | Atom feeds: walk the acquisition feeds from the root URL, following `next` links; OpenSearch description when the catalogue has one | varies | `rel="http://opds-spec.org/acquisition"` links |

Wolne Lektury's list endpoint gives slug, title, author, kind, epoch, genre and a thumbnail. The
detail call (the file URLs) is only made at fetch time, so a sync is one request. Gutenberg is one
download; we keep its `ETag`/`Last-Modified` and skip it when nothing changed.

**Sync:** a `catalog_sync` job per source, queued on first enable, by "Refresh catalogue" in
Settings, and weekly. The weekly run is checked on worker start and once a day by a timer that only
enqueues; no new scheduler is needed. It upserts in batches of 1,000 inside one transaction per
source and swaps the source's `synced_at` at the end. A failed sync leaves the old index in place.

### 4.2 Public domain is not the same everywhere

Gutenberg's "public domain" means *in the USA*. The operator is in Poland (life + 70 years). For
Gutenberg rows we parse the author's death year from the catalogue (`Prus, Bolesław, 1847-1912`).
When the author died less than 70 years before the current year, or the year is unknown, the row
gets a muted note: "Public domain in the US; check before use in the EU". We don't hide it, we
inform. Wolne Lektury items carry their own licence (`Domena publiczna` or e.g. `CC BY-SA 3.0` for
modern translations). We store and show it.

### 4.3 "Already in library"

Matching is cheap and local. Compare `discover_entries.isbn` with `books.isbn`, else a
diacritic-folded title + author surname against the active library (reuse `metadata.scoring`;
≥ 0.9 is a match). We also store `books.source_ref` (e.g. `gutenberg:1342`) on fetch, so the badge
is exact for anything we fetched ourselves.

## 5. IRC (IRCHighway `#ebooks`)

### 5.1 How the channel works

1. Connect to `irc.irchighway.net:6697` (TLS) with a nick, and join `#ebooks`. Registering the nick
   with NickServ is optional; if the operator sets a NickServ password, it is a Fernet secret.
2. `@search <terms>` in the channel. A search bot (`Search`, `SearchOok`, …) answers with a
   **DCC SEND** of a `.zip` holding a `.txt` result list, one line per file:
   `!BotName Author - Title (retail).epub  ::INFO:: 1.2MB`.
   No results comes as a NOTICE ("Sorry, no matches").
3. `!BotName Author - Title (retail).epub` in the channel. That bot NOTICEs a queue position, then
   sends the file by **DCC SEND**.

DCC SEND means *we* connect out to the IP:port the bot offers. No inbound port is needed, so it
works behind NAT, Docker and Tailscale. The container needs outbound TCP to `6697` and to the bots'
DCC ports. Passive/reverse DCC (port 0 + token) is not supported in v1.

### 5.2 Connection manager (`irc/session.py`)

- **One** connection per process, owned by a daemon thread started lazily by the first IRC job and
  closed after `IRC_IDLE_MINUTES` (default 15) with nothing to do. No connection is held open
  around the clock.
- A small hand-written client (asyncio in its own thread, `ssl` + line codec). It handles
  `PING/PONG`, `433` nick-in-use (append `_`, then digits), `KICK`/ban detection (stop and report,
  never rejoin in a loop), and NOTICE/PRIVMSG/CTCP routing. A full IRC library isn't needed; if we
  pick one, it must allow its DCC parsing to be replaced (see §5.4).
- **Channel etiquette, enforced in code:** wait `IRC_JOIN_SETTLE_SECONDS` (default 30) after the
  join before the first command (the channel bans clients that search the instant they join), at
  most one `@search` per 20 s, one outstanding `!request` per bot, and a hard cap on requests per
  hour. Searches are queued in the session, not dropped.
- Jobs talk to the session through a thread-safe queue and get futures back. Job `check()` cancels
  map onto "stop waiting, ignore the late DCC offer".

### 5.3 Jobs

- `irc_search` (fetch lane): payload `{query}`. It sends `@search`, waits up to 90 s for a DCC offer
  from a known search-bot nick or a "no matches" notice, receives the zip (≤ 5 MB), and parses it
  (`results.py`: tolerant regex, sizes normalized to bytes, extension → format, drop formats we
  can't ingest). It stores `result.items` (`bot`, `filename`, `size_bytes`, `format`, `line`) and
  caches the result for 1 h by normalized query, so repeating the same search doesn't spam the
  channel. Bots that are online right now come from the channel `NAMES`/`JOIN`/`PART`; each item
  carries `bot_online`.
- `fetch` with `source: "irc"` (fetch lane): payload `{bot, filename, library_id, folder_id}`. It
  sends the request line, tracks queue-position NOTICEs as `progress_message`, accepts only a DCC
  SEND **from that bot** whose name matches the requested file (after normalization), receives it,
  unpacks it, then ingests. Timeout `IRC_FETCH_TIMEOUT_MINUTES` (default 20). On a timeout, the job
  fails with "the bot didn't send the file"; Retry re-asks.

### 5.4 DCC receiver safety (`irc/dcc.py`)

A DCC offer is "connect to this IP and accept a file of this size" from a stranger, so:

- Accept offers only while a job waits for one, and only from the expected nick.
- The IP must be global (`ipaddress.is_global`; the same rule as `check_public_host`). No loopback,
  RFC 1918, CGNAT/Tailscale `100.64/10` or link-local. Port 1024–65535.
- The announced size must be ≤ `max_bytes` (the upload limit; the result list ≤ 5 MB). Stop
  reading at the announced size or the cap, whichever comes first. A connect and idle timeout
  applies.
- Write only into the job's work dir, under a generated name. The bot's file name is metadata, never
  a path.
- **Archives:** `.zip` via `zipfile`, `.rar` only if `unrar`/`bsdtar` is in the image (else fail
  with a clear message). Unpack into the work dir with path traversal refused, member count ≤ 50,
  total uncompressed ≤ 4× cap (zip-bomb guard). Then pick the one member with a supported format
  (prefer `.epub`). Several candidates means fail and list them.
- Nothing from IRC is executed or rendered. The file goes to `ingest`, which already treats uploads
  as untrusted (sanitizer, DRM check, sandboxed PDF agent).

## 6. Fetch → ingest

`books.ingest` takes a stream from an upload. Factor its body into
`ingest_staged(session, storage, library_id, filename, staged, folder_id, worker, enrich, seed)`:

- `fetch` stages the downloaded file with `storage.stage` (same size cap, SHA-256), then calls
  `ingest_staged`. Dedupe, the "Already in this library" skip, the conversion and enrich enqueue all
  stay in one place.
- `seed` is the source's metadata (title, author, language, year, description, isbn, series, cover
  URL). It's applied with `metadata.fields.apply_auto(source="provider:<source>")` instead of the
  filename guess. When the source has a cover URL, it's installed through `covers.install` after
  `covers.can_replace`, so it ranks like a provider cover.
- IRC has no metadata, only a file name. It goes through `parse_filename` like an upload, and the
  enrich job does the rest.
- The job's `result` is `{book_id, status: added | skipped, existing_book_id}`, and the Discover row
  updates from it.

## 7. Data model

New tables (Alembic migration):

| Table | Key columns | Notes |
|---|---|---|
| `discover_sources` | `name` (PK, e.g. `wolnelektury`, `gutenberg`, `opds:<slug>`, `irc`), `label`, `enabled`, `config_json` (OPDS root URL; IRC server/port/channel/nick), `synced_at`, `etag`, `entry_count`, `last_error` | One row per configured source |
| `discover_entries` | `id`, `source` (FK), `source_id` (slug / PG id / OPDS id), `title`, `author`, `author_death_year`, `language`, `year`, `isbn`, `subjects`, `license`, `cover_url`, `formats_json` (`{epub: url, …}` where known up front), `detail_url`, `updated_at` | Unique `(source, source_id)`; metadata only |
| `discover_fts` | FTS5 over folded `title`, `author`, `subjects` (`rowid` = `discover_entries.id`) | Same folding as `books_fts` |

Changes to existing tables:

- `books.source_ref` (nullable text, e.g. `gutenberg:1342`, `irc:SearchBot`): where the file came
  from, shown on the book page.
- `jobs.type` gains `fetch`, `irc_search`, `catalog_sync`.

Settings (`discover.*`): per-source `enabled`, `discover.irc` `{server, port, tls, channel, nick,
acknowledged_at}`, secret `discover.irc.nickserv_password` (Fernet, masked like the others).

## 8. IRC is a different kind of source (decide before building)

Wolne Lektury and Gutenberg are curated public-domain and free-licence libraries. **IRCHighway
`#ebooks` is not.** Most of what its bots serve is commercial, in-copyright books shared without the
rights holders' permission. Downloading those can be copyright infringement, depending on the
country and the book. The software itself is neutral (an IRC client with DCC, like `openbooks`),
but the design should not blur that line:

- **Off by default.** Enabling it in Settings › Discover shows a one-time acknowledgement ("Files
  from IRC are not checked for licence; you are responsible for what you download"), recorded as
  `acknowledged_at`.
- **Never labelled public domain.** IRC results have no licence badge, sit in their own section,
  and books from them carry `source_ref = irc:…`.
- **No automation.** No auto-download, no wishlist sniping, no "fetch everything by this author".
  One click, one file.
- This repository is **public**. Shipping an IRC ebook client in it is a visible choice. One
  alternative is to build the IRC source behind a separate, optional module or keep it out of the
  public image (e.g. a build arg). It's worth deciding that up front.

## 9. API (`/api/v1`)

- `GET /discover/sources` → sources with `enabled`, `synced_at`, `entry_count`, `last_error`,
  `kind` (`catalog` | `irc`)
- `PATCH /discover/sources/{name}` (`enabled`, `config`); `POST /discover/sources` (add an OPDS
  catalogue by URL: queues a `catalog_sync`; `422` if the root isn't an OPDS feed, found by that
  job); `DELETE /discover/sources/{name}` (OPDS only; drops its entries)
- `POST /discover/sources/{name}/sync` → `202` with a `catalog_sync` job; `409` while one runs
- `GET /discover/search?q=&source=&language=&library_id=&limit=` → local results only, each with
  `in_library_book_id`. No network.
- `POST /discover/irc-searches` (`q`) → `202` with an `irc_search` job (or the cached result's job);
  `409` when IRC is disabled. Results via `GET /jobs/{id}` → `result.items`.
- `POST /discover/fetch` (`library_id`, `folder_id?`, and either `{entry_id, format?}` or
  `{irc: {bot, filename}}`) → `202` with a `fetch` job; `409` while the same entry/file is already
  being fetched into that library
- `GET /settings` / `PATCH /settings` gain `discover` (§7).

## 10. Frontend

- `views/DiscoverView.vue` and route `/discover`; sidebar item under the library list.
- `api/discover.ts` and types in `api/types.ts` matching the schemas.
- `stores/discover.ts`: query, source chips, results. IRC search jobs are polled through the
  existing jobs store (the same pattern as `EnrichDialog`).
- `components/DiscoverResult.vue`: row, format picker, Add → progress → "Open". Uses the existing
  tokens. Licence and EU notes go behind ⓘ tooltips (§3.9 "Helper text").
- Settings › Discover: source toggles, "Refresh catalogue" with the last sync time and entry count,
  "Add OPDS catalogue…", and the IRC block (server, channel, nick, NickServ password, the
  acknowledgement).
- Search input is debounced at ~120 ms, the same as the library search.

## 11. Configuration (env)

`ALEXANDRIA_FETCH_CONCURRENCY` (2), `DISCOVER_SYNC_INTERVAL_DAYS` (7), `IRC_IDLE_MINUTES` (15),
`IRC_JOIN_SETTLE_SECONDS` (30), `IRC_SEARCH_TIMEOUT_SECONDS` (90), `IRC_FETCH_TIMEOUT_MINUTES` (20),
`IRC_MAX_REQUESTS_PER_HOUR` (20).

## 12. Testing

- Sources: recorded fixtures (a trimmed `pg_catalog.csv`, a Wolne Lektury list/detail JSON, an OPDS
  root + paged acquisition feed) served by `httpx.MockTransport` via `use_transport`. No network,
  as now.
- Catalogue: the upsert is idempotent, an unchanged ETag skips the sync, a failed sync keeps the old
  rows, and Polish folding works in `discover_fts` ("Bolesław Prus" ↔ "boleslaw prus").
- Fetch: the seed metadata gets the `provider:` source and doesn't overwrite `user` fields; dedupe
  across libraries; the "Already in this library" skip.
- IRC: a fake IRC server and fake DCC sender (`asyncio` on `127.0.0.1`, with the public-IP check
  injected as permissive in tests only), and the result-file parser on real-world-shaped lines. Also
  test the etiquette timers (fake clock), and that DCC is refused for a private IP, an unexpected
  nick, an oversized offer, zip traversal, a zip bomb and several candidate members. Cancelling
  mid-transfer must be covered too.

## 13. Milestones

1. **6a — Open libraries:** fetch-lane worker, `ingest_staged` refactor, `discover_*` tables, the
   Wolne Lektury and Gutenberg sources, local search, the fetch job, Discover view and settings.
2. **6b — OPDS:** generic OPDS source (Standard Ebooks, Feedbooks PD, Calibre-Web), "Add OPDS
   catalogue".
3. **6c — IRC (opt-in):** session manager, DCC receiver, the search/fetch jobs, the IRC section and
   settings. Only once §8 is decided.

## 14. Open questions

1. IRC in the public repo and image, or as a separate optional module (§8)?
2. Should Discover add into the active library only, or offer a library picker per Add?
3. Wolne Lektury also publishes audiobooks and daisy files. Should we ignore them (our assumption)?
4. Gutenberg mirror choice: the main site is fine for single downloads. Should we let the operator
   set a mirror base URL anyway?
