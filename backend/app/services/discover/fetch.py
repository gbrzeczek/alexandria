"""The ``fetch`` job: download a catalogue entry's file and add it like an upload (SPEC §3.10).

The file goes through ``books.ingest_staged``, so dedupe, the "Already in this library" skip, the
conversion and the metadata job behave exactly as for an upload. The catalogue's own metadata is
applied as ``provider:<source>`` (above a filename guess, below the file's embedded metadata and
anything the operator chose), and its cover is installed when nothing better is there. The
metadata job runs without external lookups: the catalogue already identified the book.
"""

import json
import logging
import re

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import SUPPORTED_FORMATS, Settings
from app.core.db import Database
from app.models import Book, DiscoverEntry, DiscoverSource, Job, Library
from app.schemas import ACTIVE_JOB_STATUSES, DiscoverFetchRequest, EnrichRequest, JobStatus
from app.services import books as book_service
from app.services import covers
from app.services import folders as folder_service
from app.services import jobs as job_service
from app.services.discover.base import Source, ordered, seed
from app.services.discover.sources import SOURCES
from app.services.errors import Conflict, Invalid, NotFound
from app.services.job_base import JobContext, JobError
from app.services.metadata.http import FetchError, PoliteClient, ProviderUnavailable
from app.services.storage import Storage
from app.services.worker import Worker

logger = logging.getLogger("alexandria.discover")

FETCH = "fetch"
_UNSAFE = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')
# What a real file of each format starts with; a mirror answering 200 with an HTML page is no book.
_MAGIC = {"epub": (b"PK\x03\x04",), "pdf": (b"%PDF",), "mobi": (), "azw3": (), "fb2": (), "txt": ()}


# --- Enqueueing (in the request) -----------------------------------------------------------


def _active(session: Session, library_id: int, entry_id: int) -> Job | None:
    return session.scalar(
        select(Job)
        .where(
            Job.type == FETCH,
            Job.status.in_(list(ACTIVE_JOB_STATUSES)),
            func.json_extract(Job.payload_json, "$.entry_id") == entry_id,
            func.json_extract(Job.payload_json, "$.library_id") == library_id,
        )
        .limit(1)
    )


def enqueue_fetch(session: Session, worker: Worker, req: DiscoverFetchRequest) -> Job:
    if session.get(Library, req.library_id) is None:
        raise NotFound("Library not found")
    folder_service.get_in_library(session, req.library_id, req.folder_id)
    entry = session.get(DiscoverEntry, req.entry_id)
    if entry is None:
        raise NotFound("This book is no longer in the catalogue")
    source = session.get(DiscoverSource, entry.source)
    impl = SOURCES.get(source.kind) if source is not None else None
    if source is None or impl is None or not source.enabled:
        raise Invalid("This source is turned off")
    offered = ordered(impl.formats(entry))
    fmt = (req.format or (offered[0] if offered else "")).lower()
    if fmt not in offered or fmt not in SUPPORTED_FORMATS:
        raise Invalid(f"{source.label} does not offer this book as {fmt or 'a supported format'}")
    if session.scalar(
        select(Book.id).where(
            Book.library_id == req.library_id,
            Book.deleted_at.is_(None),
            Book.source_ref == f"{source.name}:{entry.source_id}",
        )
    ):
        raise Conflict("This book is already in the library")
    if _active(session, req.library_id, entry.id) is not None:
        raise Conflict("This book is already being added to the library")
    return job_service.enqueue(
        session,
        worker,
        FETCH,
        payload={
            "entry_id": entry.id,
            "library_id": req.library_id,
            "folder_id": req.folder_id,
            "format": fmt,
            "source": source.name,
            "title": entry.title,
            "author": entry.author,
        },
    )


# --- The job -------------------------------------------------------------------------------


def file_name(entry: DiscoverEntry, fmt: str) -> str:
    stem = f"{entry.author} - {entry.title}" if entry.author else entry.title
    stem = _UNSAFE.sub(" ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" .")[:180] or "book"
    return f"{stem}.{fmt}"


def looks_like(path_head: bytes, fmt: str) -> bool:
    magic = _MAGIC.get(fmt, ())
    if magic:
        return path_head.startswith(magic)
    head = path_head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    # A text format may be anything except an HTML error or landing page.
    return not head.startswith((b"<!doctype html", b"<html"))


class FetchHandler:
    def __init__(
        self,
        db: Database,
        storage: Storage,
        settings: Settings,
        http: PoliteClient,
        main_worker: Worker,
    ) -> None:
        self.db = db
        self.storage = storage
        self.settings = settings
        self.http = http
        # Conversion and metadata jobs of the new book run in the main lane.
        self.main_worker = main_worker

    def on_enqueue(self, session: Session, job: Job) -> None:
        pass

    def finalize(self, session: Session, job: Job, status: JobStatus) -> None:
        pass

    def run(self, ctx: JobContext) -> None:
        p = ctx.payload
        fmt = str(p.get("format") or "epub")
        with self.db.sessionmaker() as s:
            entry = s.get(DiscoverEntry, int(p["entry_id"]))  # type: ignore[arg-type]
            if entry is None:
                raise JobError("This book is no longer in the catalogue")
            source = s.get(DiscoverSource, entry.source)
            impl = SOURCES.get(source.kind) if source is not None else None
            if source is None or impl is None:
                raise JobError("This source was removed")
            s.expunge(entry)
            s.expunge(source)

        ctx.progress(0.05, f"Downloading from {source.label}")
        try:
            candidates = impl.downloads(self.http, source, entry, fmt)
        except (ProviderUnavailable, FetchError) as exc:
            raise JobError(f"{source.label}: {exc}") from exc
        if not candidates:
            raise JobError(f"{source.label} has no {fmt.upper()} file for this book")

        dest = ctx.work_dir / "download"
        downloaded = None
        problems: list[str] = []
        for i, cand in enumerate(candidates):
            ctx.check()
            ctx.log("download", cand.url)
            try:
                res = self.http.download(
                    cand.provider,
                    cand.url,
                    dest,
                    max_bytes=self.settings.max_upload_bytes,
                    interval=impl.interval,
                    check=ctx.check,
                )
            except (ProviderUnavailable, FetchError) as exc:
                problems.append(f"{_host(cand.url)}: {exc}")
                ctx.log("download", f"Failed: {exc}")
                continue
            if res.status_code != 200:
                problems.append(f"{_host(cand.url)}: HTTP {res.status_code}")
                ctx.log("download", f"Not there (HTTP {res.status_code})")
                continue
            with dest.open("rb") as f:
                head = f.read(64)
            if res.size == 0 or not looks_like(head, fmt):
                problems.append(f"{_host(cand.url)}: not a {fmt.upper()} file")
                ctx.log("download", f"The answer is not a {fmt.upper()} file")
                dest.unlink(missing_ok=True)
                continue
            downloaded = res
            ctx.log("download", f"{res.size:,} bytes from {_host(res.url)}")
            if i and candidates[0].provider != cand.provider:
                ctx.log("download", "Used the next address after the mirror failed")
            break
        if downloaded is None:
            raise JobError("Could not download the book: " + "; ".join(dict.fromkeys(problems)))

        ctx.check()
        # Fetched before the book exists, so it is in place before the conversion embeds it.
        cover = self._fetch_cover(ctx, impl, source, entry)
        ctx.progress(0.8, "Adding to the library")
        with dest.open("rb") as f:
            staged = self.storage.stage(f, self.settings.max_upload_bytes)
        library_id = int(p["library_id"])  # type: ignore[arg-type]
        folder_id = p.get("folder_id")
        enrich = (
            EnrichRequest(lookup=False, auto_apply=True) if self.settings.enrich_on_upload else None
        )
        with self.db.sessionmaker() as s:
            if s.get(Library, library_id) is None:
                self.storage.discard(staged)
                raise JobError("The library was deleted")
            try:
                folder_service.get_in_library(s, library_id, folder_id)  # type: ignore[arg-type]
            except (NotFound, Invalid):  # the folder was deleted meanwhile
                folder_id = None
            result = book_service.ingest_staged(
                s,
                self.storage,
                library_id,
                file_name(entry, fmt),
                staged,
                folder_id,  # type: ignore[arg-type]
                self.main_worker,
                enrich,
                book_service.Seed(
                    seed(entry), f"provider:{source.name}", f"{source.name}:{entry.source_id}"
                ),
            )
            if result.status == "rejected":
                raise JobError(result.reason or "The file could not be added")
            book_id = result.book.id if result.book else result.existing_book_id
            book = s.get(Book, book_id)
            cover_source = f"provider:{source.name}"
            if (
                book is not None
                and result.status == "added"
                and cover is not None
                and covers.can_replace(book.asset, cover_source)
            ):
                covers.install(self.storage, book.asset, cover, cover_source)
                ctx.log("cover", f"Cover from {source.label}")
            if book is not None:
                s.execute(
                    update(Job)
                    .where(Job.id == ctx.job_id)
                    .values(
                        book_id=book.id,
                        asset_id=book.asset_id,
                        result_json=json.dumps(
                            {
                                "status": result.status,
                                "book_id": book.id,
                                "existing_book_id": result.existing_book_id,
                                "format": fmt,
                                "downloaded_from": _host(downloaded.url),
                            }
                        ),
                    )
                )
                s.commit()
        self.main_worker.wake()

        if result.status == "skipped":
            ctx.log("library", "Already in this library")
            return
        ctx.log("library", f"Added as book #{book_id}")

    def _fetch_cover(
        self, ctx: JobContext, impl: Source, source: DiscoverSource, entry: DiscoverEntry
    ) -> covers.NormalizedCover | None:
        ctx.progress(0.7, "Fetching the cover")
        try:
            url = impl.cover(self.http, source, entry)
            return covers.normalize(self.http.get_image(url)) if url else None
        except (ProviderUnavailable, FetchError, covers.CoverError) as exc:
            ctx.log("cover", f"No cover: {exc}")
            return None


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    return urlsplit(url).hostname or url
