"""The ``catalog_sync`` job: mirror a source's catalogue into ``discover_entries`` (SPEC §3.10).

The whole catalogue is downloaded and parsed before anything is written, so a failed or cancelled
sync leaves the previous index in place. Rows are upserted by ``(source, source_id)``, entries that
left the catalogue are dropped, and the source's ``discover_fts`` rows are rebuilt with
diacritic-folded text (the same folding as ``books_fts``).

Syncs are queued when a source is enabled, by "Refresh catalogue", and by :class:`Scheduler` every
``DISCOVER_SYNC_INTERVAL_DAYS``.
"""

import json
import logging
import threading
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import Database
from app.core.text import fold
from app.models import DiscoverEntry, DiscoverSource, Job, utcnow
from app.schemas import ACTIVE_JOB_STATUSES, JobStatus
from app.services import jobs as job_service
from app.services.discover.base import Entry, SyncContext
from app.services.discover.sources import SOURCES
from app.services.errors import Conflict, NotFound
from app.services.job_base import JobContext, JobError
from app.services.metadata.http import FetchError, PoliteClient, ProviderUnavailable
from app.services.worker import Worker

logger = logging.getLogger("alexandria.discover")

CATALOG_SYNC = "catalog_sync"
BATCH = 2000
# After a failed scheduled sync, wait this long before the scheduler tries again.
RETRY_AFTER = timedelta(hours=6)


def get_source(session: Session, name: str) -> DiscoverSource:
    source = session.get(DiscoverSource, name)
    if source is None:
        raise NotFound("Source not found")
    return source


def active_sync(session: Session, name: str) -> Job | None:
    return session.scalar(
        select(Job)
        .where(
            Job.type == CATALOG_SYNC,
            Job.status.in_(list(ACTIVE_JOB_STATUSES)),
            func.json_extract(Job.payload_json, "$.source") == name,
        )
        .limit(1)
    )


def enqueue_sync(session: Session, worker: Worker, source: DiscoverSource) -> Job:
    """Queue a sync of ``source`` in the caller's transaction (caller commits and wakes)."""
    if active_sync(session, source.name) is not None:
        raise Conflict("This catalogue is already being refreshed")
    return job_service.enqueue(
        session, worker, CATALOG_SYNC, payload={"source": source.name, "title": source.label}
    )


# --- Writing the index ---------------------------------------------------------------------


def _row(source: str, e: Entry, now: object) -> dict[str, object]:
    return {
        "source": source,
        "source_id": e.source_id,
        "title": e.title,
        "author": e.author,
        "author_death_year": e.author_death_year,
        "language": e.language,
        "year": e.year,
        "isbn": e.isbn,
        "subjects": e.subjects,
        "license": e.license,
        "cover_url": e.cover_url,
        "cover_color": e.cover_color,
        "image_url": e.image_url,
        "formats_json": json.dumps(e.formats, ensure_ascii=False),
        "detail_url": e.detail_url,
        "updated_at": now,
    }


def _unindex(session: Session, ids: list[int]) -> None:
    for i in range(0, len(ids), BATCH):
        session.execute(
            text("DELETE FROM discover_fts WHERE rowid IN (SELECT value FROM json_each(:ids))"),
            {"ids": json.dumps(ids[i : i + BATCH])},
        )


def store(
    db: Database, source_name: str, entries: list[Entry], check: Callable[[], None] = lambda: None
) -> int:
    """Upsert ``entries`` as the complete catalogue of ``source_name``; returns the entry count."""
    unique: dict[str, Entry] = {}
    for e in entries:
        unique.setdefault(e.source_id, e)
    now = utcnow()
    with db.sessionmaker() as s:
        existing = dict(
            s.execute(
                select(DiscoverEntry.source_id, DiscoverEntry.id).where(
                    DiscoverEntry.source == source_name
                )
            ).all()
        )
        gone = [i for sid, i in existing.items() if sid not in unique]
        _unindex(s, gone)
        for i in range(0, len(gone), BATCH):
            s.execute(delete(DiscoverEntry).where(DiscoverEntry.id.in_(gone[i : i + BATCH])))
        s.commit()

    rows = [_row(source_name, e, now) for e in unique.values()]
    for i in range(0, len(rows), BATCH):
        check()
        with db.sessionmaker() as s:
            stmt = insert(DiscoverEntry).values(rows[i : i + BATCH])
            updated = {c: stmt.excluded[c] for c in rows[0] if c not in ("source", "source_id")}
            s.execute(
                stmt.on_conflict_do_update(index_elements=["source", "source_id"], set_=updated)
            )
            s.commit()

    # Rebuild this source's full-text rows in one transaction, so search never sees it half-done.
    with db.sessionmaker() as s:
        indexed = s.execute(
            select(
                DiscoverEntry.id, DiscoverEntry.title, DiscoverEntry.author, DiscoverEntry.subjects
            ).where(DiscoverEntry.source == source_name)
        ).all()
        _unindex(s, [r[0] for r in indexed])
        params = [
            {
                "id": r[0],
                "title": fold(r[1] or ""),
                "author": fold(r[2] or ""),
                "subjects": fold(r[3] or ""),
            }
            for r in indexed
        ]
        for i in range(0, len(params), BATCH):
            s.execute(
                text(
                    "INSERT INTO discover_fts(rowid, title, author, subjects) "
                    "VALUES (:id, :title, :author, :subjects)"
                ),
                params[i : i + BATCH],
            )
        s.commit()
    return len(unique)


def drop_entries(session: Session, source_name: str) -> None:
    ids = list(session.scalars(select(DiscoverEntry.id).where(DiscoverEntry.source == source_name)))
    _unindex(session, ids)
    session.execute(delete(DiscoverEntry).where(DiscoverEntry.source == source_name))


# --- The job -------------------------------------------------------------------------------


class CatalogSyncHandler:
    def __init__(self, db: Database, settings: Settings, http: PoliteClient) -> None:
        self.db = db
        self.settings = settings
        self.http = http

    def on_enqueue(self, session: Session, job: Job) -> None:
        pass

    def finalize(self, session: Session, job: Job, status: JobStatus) -> None:
        if status in (JobStatus.failed, JobStatus.cancelled):
            source = session.get(DiscoverSource, json.loads(job.payload_json).get("source"))
            if source is not None:
                source.last_error = job.error_message or "Cancelled"

    def run(self, ctx: JobContext) -> None:
        name = str(ctx.payload.get("source"))
        with self.db.sessionmaker() as s:
            source = s.get(DiscoverSource, name)
            if source is None:
                raise JobError("This source was removed")
            impl = SOURCES.get(source.kind)
            if impl is None:
                raise JobError(f"Unknown source kind: {source.kind}")
            s.expunge(source)

        ctx.progress(0.05, "Downloading the catalogue")
        ctx.log("sync", f"Refreshing {source.label}")
        sync_ctx = SyncContext(
            work_dir=ctx.work_dir,
            log=lambda m: ctx.log("sync", m),
            check=ctx.check,
            max_bytes=self.settings.max_upload_bytes,
        )
        try:
            catalogue = impl.sync(self.http, source, sync_ctx)
        except ProviderUnavailable as exc:
            raise JobError(f"{source.label} is unavailable right now ({exc})") from exc
        except FetchError as exc:
            raise JobError(f"{source.label}: {exc}") from exc
        ctx.check()

        if catalogue.entries is None:
            ctx.log("sync", "The catalogue has not changed")
            count = None
        else:
            if not catalogue.entries:
                raise JobError(f"{source.label} returned an empty catalogue; keeping the old one")
            ctx.progress(0.5, f"Indexing {len(catalogue.entries):,} books")
            count = store(self.db, name, catalogue.entries, ctx.check)
            ctx.log("sync", f"{count:,} books in the catalogue")
            if catalogue.partial:
                ctx.log(
                    "sync", "Stopped at the page limit; the rest of the catalogue is not indexed"
                )

        with self.db.sessionmaker() as s:
            row = s.get(DiscoverSource, name)
            if row is not None:
                row.synced_at = utcnow()
                row.etag = catalogue.etag
                row.last_error = None
                if count is not None:
                    row.entry_count = count
                    row.partial = catalogue.partial
                s.execute(
                    text("UPDATE jobs SET result_json = :r WHERE id = :id"),
                    {
                        "r": json.dumps(
                            {"source": name, "changed": count is not None, "count": count}
                        ),
                        "id": ctx.job_id,
                    },
                )
                s.commit()


# --- Scheduling ----------------------------------------------------------------------------


def due_sources(session: Session, interval: timedelta) -> list[DiscoverSource]:
    """Enabled sources whose catalogue is older than ``interval`` (or missing), unless a sync is
    queued or one was attempted recently (a failing source is retried after ``RETRY_AFTER``)."""
    now = utcnow()
    due = []
    for source in session.scalars(select(DiscoverSource).where(DiscoverSource.enabled)):
        if source.synced_at is not None and source.synced_at > now - interval:
            continue
        last = session.scalar(
            select(func.max(Job.created_at)).where(
                Job.type == CATALOG_SYNC,
                func.json_extract(Job.payload_json, "$.source") == source.name,
            )
        )
        if last is not None and last.replace(tzinfo=now.tzinfo) > now - RETRY_AFTER:
            continue
        if active_sync(session, source.name) is None:
            due.append(source)
    return due


def schedule_due(db: Database, worker: Worker, interval: timedelta) -> int:
    with db.sessionmaker() as s:
        sources = due_sources(s, interval)
        for source in sources:
            enqueue_sync(s, worker, source)
        s.commit()
    if sources:
        worker.wake()
    return len(sources)


class Scheduler:
    """Checks for due catalogues at start and then hourly; it only enqueues jobs."""

    def __init__(self, db: Database, worker: Worker, interval: timedelta) -> None:
        self.db = db
        self.worker = worker
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, every_seconds: float = 3600.0) -> None:
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    schedule_due(self.db, self.worker, self.interval)
                except Exception:
                    logger.exception("catalogue scheduling failed")
                self._stop.wait(every_seconds)

        self._thread = threading.Thread(target=loop, name="alexandria-discover-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
