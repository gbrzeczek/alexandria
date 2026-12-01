"""Web clips: a web article into the library as a reader-mode EPUB (SPEC §3.11).

The request only validates the link, checks for a repeat and queues a ``clip`` job on the fetch
lane (``app.state.fetch_worker``); the job downloads the page, picks the article's blocks, fetches
its images, builds and sanitises the EPUB, and adds it through ``books.ingest_staged``.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Book, Job, Library
from app.schemas import ACTIVE_JOB_STATUSES, BookSource, ClipRequest
from app.services import folders as folder_service
from app.services import jobs as job_service
from app.services.errors import Invalid, NotFound
from app.services.worker import Worker

from .job import CLIP, ClipHandler
from .urls import check_url, host_label, normalize_url

__all__ = ["CLIP", "JOB_TYPES", "ClipHandler", "book_source", "enqueue_clip", "existing_book"]

JOB_TYPES = (CLIP,)
REF_PREFIX = "web:"


def existing_book(session: Session, library_id: int, ref_url: str) -> int | None:
    return session.scalar(
        select(Book.id).where(
            Book.library_id == library_id,
            Book.deleted_at.is_(None),
            Book.source_ref == REF_PREFIX + ref_url,
        )
    )


def _active(session: Session, library_id: int, ref_url: str) -> Job | None:
    return session.scalar(
        select(Job)
        .where(
            Job.type == CLIP,
            Job.status.in_(list(ACTIVE_JOB_STATUSES)),
            func.json_extract(Job.payload_json, "$.ref_url") == ref_url,
            func.json_extract(Job.payload_json, "$.library_id") == library_id,
        )
        .limit(1)
    )


def enqueue_clip(
    session: Session, worker: Worker, req: ClipRequest
) -> tuple[Job | None, int | None, Job | None]:
    """``(queued job, existing book id, job already on its way)``; exactly one is set."""
    try:
        url = check_url(req.url)
        ref_url = normalize_url(url)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    if session.get(Library, req.library_id) is None:
        raise NotFound("Library not found")
    folder_service.get_in_library(session, req.library_id, req.folder_id)
    if not req.again and (book_id := existing_book(session, req.library_id, ref_url)) is not None:
        return None, book_id, None
    if (running := _active(session, req.library_id, ref_url)) is not None:
        return None, None, running
    job = job_service.enqueue(
        session,
        worker,
        CLIP,
        payload={
            "url": url,
            "ref_url": ref_url,
            "library_id": req.library_id,
            "folder_id": req.folder_id,
            "again": req.again,
            "title": url,
            "site": host_label(url),
            "format": "epub",
        },
    )
    return job, None, None


def book_source(ref: str | None) -> BookSource | None:
    """The "From <site>" line on the book page of a clipped article."""
    if not ref or not ref.startswith(REF_PREFIX):
        return None
    url = ref[len(REF_PREFIX) :]
    return BookSource(ref=ref, label=host_label(url), url=url)
