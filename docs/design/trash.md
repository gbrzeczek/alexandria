# Design: Trash — deleting with undo

Status: **proposal**, not implemented. When it is built, the settled behaviour moves into
`SPEC.md` (§3.5 and §4–5) and that text wins where the two differ.

## 1. Goal

Today a delete is final. `books.delete_books` removes the `books` rows, and any asset no other
row references is removed from disk in the same request. One wrong bulk delete after a Cmd+A
loses originals, conversions that cost AI tokens, and every metadata edit, with no way back.

**Trash** makes a delete a move: deleted books disappear from the library at once, stay
recoverable for a while (30 days by default), and are only then removed for good. A toast offers
**Undo** right after a delete.

**Non-goals.** No version history of metadata edits. No trash for folders as objects. A deleted
folder already keeps its books (they move up a level), so there is nothing to lose. No undo for
**deleting a whole library**, which stays a hard delete behind its confirmation dialog (§9, open
question 1).

## 2. User flow

1. Select books → **Delete** in the selection bar (or Delete on the book page). There is no
   confirmation dialog any more. The books leave the grid at once, and a toast says
   "Moved 12 books to Trash · **Undo**" for ~8 s.
2. **Undo** restores them exactly as they were: same folder, metadata, favorites, progress, send
   history.
3. Later: sidebar → the library's **Trash** (under the folder tree, with a count, hidden when
   empty). A grid of trashed books, newest deletion first, each saying "Deleted 3 days ago ·
   removed in 27 days". Selecting gives **Restore** and **Delete forever**. A header button
   **Empty Trash** (with a confirmation that says how much disk space it frees) clears it.
4. Opening a trashed book shows the book page with a banner "In Trash · Restore". Reading,
   sending, converting and metadata lookups are disabled; downloading the files still works.
5. After the retention period the book is removed for good, and its files with it unless another
   book still uses them.

## 3. Behaviour

### 3.1 What "in Trash" means

A trashed book is a `books` row with `deleted_at` set. It keeps everything (folder, metadata,
`metadata_sources`, progress, `send_logs`) so restoring is just clearing `deleted_at`.

Trashed books are **invisible everywhere a live book is listed or counted**:

| Place | Today | With Trash |
|---|---|---|
| `list_books` (grid, filters, sort) | all rows | `deleted_at IS NULL`, unless `trashed=true` |
| `books_fts` search | all rows | unindexed on trash, reindexed on restore (search code unchanged) |
| Library / folder `book_count` | all rows | live rows only |
| Book page "Also in" (`detail.siblings`) | all rows of the asset | live rows only |
| Discover "In library" (`discover/search.py`) | all rows | live rows only, so the result offers **Add** again |
| Kindle page and send history | all logs | kept; a trashed book's entries say "(in Trash)" |
| Jobs view | all jobs | kept; titles of trashed books say "(in Trash)" |

### 3.2 Moving to Trash

`trash_books(session, book_ids)` replaces `delete_books` for the normal delete:

- sets `deleted_at = now` and removes the rows from `books_fts`;
- cancels the **book's own** queued work: `send`, `enrich`, `cover`, `writeback` jobs with that
  `book_id` (running ones get `cancel_requested`, as cancel does today);
- leaves **asset-level** work alone: a running `convert` keeps running, because another library
  may hold the same file, and a finished conversion is worth keeping for a restore;
- touches no file on disk.

All of this is a few UPDATEs, so it runs in the request.

### 3.3 Restoring

`restore_books(session, book_ids)` clears `deleted_at` and reindexes FTS. If the book's folder was
deleted meanwhile, `folder_id` is already `NULL` (FK `SET NULL`) or was moved up by folder delete,
so the book lands at the library root or the parent folder. No special case is needed.

### 3.4 Re-adding a book that is in Trash

`(library_id, asset_id)` is unique, and a trashed row still occupies it. When the same file comes
in again, **restore the trashed row instead of refusing**:

- **Upload / Discover fetch** (`_ingest_staged`): if the existing row is trashed, restore it, move
  it to the upload's target folder, and return `status="restored"` ("Restored from Trash").
  Catalogue metadata from a fetch is applied with `apply_auto` as for a new book, so operator
  edits on the trashed row still win.
- **Copy to library** into a library whose Trash holds the same asset: restore that row and move
  it to the target folder. The trashed row's own metadata is kept (it is that library's history).
- **Discover fetch 409** ("already fetched from this entry") ignores trashed rows; the fetch then
  restores, as above.

### 3.5 Removing for good (purge)

`purge_books(session, storage, book_ids)` is today's `delete_books`, renamed: delete the rows,
then remove assets **no row references, trashed or not**. Invariant 2 holds unchanged, because a
trashed row still references its asset, so a file is never removed while it is in someone's Trash.

Purge happens through:

1. **Delete forever** / **Empty Trash** in the Trash view (request, as delete is today).
2. **Retention**: the maintenance scheduler (§4) purges rows with
   `deleted_at < now − trash.retention_days`.
3. **Deleting a library**: purges its live and trashed books (unchanged behaviour).

`trash.retention_days = 0` means "delete immediately", which is the old behaviour, for operators
who want it. Then the selection bar asks for confirmation again and no Undo is offered.

### 3.6 Space accounting

The Trash header shows "N books · frees X MB when emptied": the summed `original_size_bytes` +
`epub_size_bytes` of assets referenced **only** by trashed rows (in any library). This is one
query, and it reuses the orphan condition from purge.

## 4. Maintenance scheduler

The Discover `Scheduler` (`services/discover/catalog.py`) is a thread that wakes hourly and
only enqueues work. Generalize it into `services/maintenance.py` with a list of hourly tasks:

- `discover.schedule_due` (as today);
- `trash.purge_expired`: purge books whose retention ran out. Batched (≤ 500 rows per pass), so
  a huge Trash spreads over several hours instead of stalling the thread.

Purge does DB deletes and `rmtree` of asset directories: local, quick, and not a conversion or a
network call, so it runs in the scheduler thread rather than as a job (invariant 4 concerns
request handlers and external work). A failure is logged and retried on the next tick.

## 5. Data model

| Change | Notes |
|---|---|
| `books.deleted_at` (`UTCDateTime`, nullable) | `NULL` = live |
| Index `ix_books_library_deleted (library_id, deleted_at)` | the grid filter and the Trash view |
| `settings` key `trash.retention_days` (int, default 30, 0–365) | 0 = delete immediately |

Alembic migration: add the column and the index. Existing rows stay live.

## 6. API (`/api/v1`)

- `POST /libraries/{id}/books/bulk`:
  - `delete` **moves to Trash** (`affected` = trashed ids). With `trash.retention_days = 0` it
    purges as today.
  - new `restore` (trashed → live) and `purge` (trashed only; `422` for live books, so a client
    bug can't hard-delete from the grid).
  - every other action (`send`, `convert`, `enrich`, `move`, `copy`, `favorite`) returns `404` for
    trashed ids, as if they were absent.
- `DELETE /books/{id}` → moves to Trash (`204`); `?permanent=true` purges, only for a trashed
  book (`409` otherwise).
- `GET /libraries/{id}/books?trashed=true`: the Trash listing, default sort `deleted_at desc`;
  items carry `deleted_at` and `purge_at`.
- `GET /libraries/{id}/trash` → `{count, freed_bytes, retention_days}` (the header).
- `POST /libraries/{id}/trash/empty` → `{purged: n}`.
- `GET /books/{id}` works for trashed books and carries `deleted_at`. `PATCH`, `/send`,
  `/convert`, `/enrich`, `/enrich/apply`, `/cover`, `PUT /progress` return `409` "In Trash —
  restore it first". `/files/*` still serve.
- `UploadResult.status` gains `restored`.
- `GET /settings` / `PATCH /settings`: `trash.retention_days`.

## 7. Frontend

- `LibraryView`: Delete sends `bulk delete` with no confirm dialog, then removes the covers
  optimistically and shows the Undo toast (`bulk restore` with the same ids). The toast outlives a
  route change; a second delete replaces it, and its Undo covers only the second batch.
- Sidebar: **Trash** item at the bottom of the library's folder tree with the count; route
  `/l/:slug/trash`, reusing `LibraryView`/`CoverGrid` in a trash mode: covers dimmed, caption
  "Removed in N days", a selection bar with Restore / Delete forever, and Empty Trash in the header.
- `BookDetailView`: "In Trash" banner with Restore; actions disabled, downloads kept.
- Upload results: "Restored from Trash" for `restored`.
- Settings › Library: "Keep deleted books for [30] days" (0 = "Delete immediately").
- Library delete dialog: unchanged, but it says the library's Trash goes too.

## 8. Testing

- Trash → hidden from listing, FTS, counts, `also_in`, Discover `in_library_book_id`; restore
  brings all of them back exactly (folder, sources, progress, send logs).
- Trash cancels the book's queued send/enrich/writeback jobs but not a running conversion.
- Re-upload, Discover fetch and copy-to-library of a trashed asset restore the row
  (`status="restored"`); fetch metadata does not overwrite `user` fields on the restored row.
- Purge: an asset shared with a **trashed** row in another library is kept; an asset only trashed
  rows reference is removed with its directory; files go after the commit.
- Retention: rows older than the setting are purged in batches; `retention_days = 0` purges at
  once and bulk `delete` behaves as before.
- Guarded endpoints return `409` for trashed books; bulk `purge` refuses live books.
- Migration: upgrade and downgrade on a populated database.

## 9. Open questions

1. **Library deletion into Trash?** Keeping the library row with `deleted_at` would make it
   recoverable, but it touches folders, Kindle defaults and the switcher. Proposed: not now; the
   confirmation dialog stays.
2. **Restore into a deleted folder:** the book lands at the root (or the parent folder), and the
   toast says where. Recreating the folder would need the folder's name kept, which is not worth it.
3. **Trash across libraries:** one Trash per library (proposed), matching library isolation, or a
   global Trash page? Per library keeps every other view unchanged.
