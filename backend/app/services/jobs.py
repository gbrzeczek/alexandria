"""Job queue operations used by the API: enqueue, list, retry, cancel.

Request handlers never run job work themselves (AGENTS.md invariant 4); they add rows here and wake
the worker.
"""

import json
from collections.abc import Sequence

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import Book, BookAsset, Job, utcnow
from app.schemas import ACTIVE_JOB_STATUSES, JobDetail, JobOut, JobPage, JobStatus
from app.services.errors import Conflict, Invalid, NotFound
from app.services.worker import Worker, append_log


def active_for_asset(session: Session, asset_id: int, job_type: str) -> Job | None:
    return session.scalar(
        select(Job)
        .where(
            Job.asset_id == asset_id,
            Job.type == job_type,
            Job.status.in_(list(ACTIVE_JOB_STATUSES)),
        )
        .order_by(Job.id.desc())
        .limit(1)
    )


def enqueue(
    session: Session,
    worker: Worker,
    job_type: str,
    *,
    asset_id: int | None = None,
    book_id: int | None = None,
    payload: dict[str, object] | None = None,
) -> Job:
    """Add a job in the caller's transaction. The caller commits, then calls ``worker.wake()``."""
    job = Job(
        type=job_type,
        asset_id=asset_id,
        book_id=book_id,
        payload_json=json.dumps(payload or {}, ensure_ascii=False),
        status=JobStatus.queued,
        progress=0.0,
        log_text="",
        attempts=0,
        cancel_requested=False,
    )
    session.add(job)
    session.flush()
    append_log(session, job.id, "queue", "Queued")
    handler = worker.handlers.get(job_type)
    if handler is not None:
        handler.on_enqueue(session, job)
    return job


def get(session: Session, job_id: int) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise NotFound("Job not found")
    return job


def _serialize(session: Session, jobs: Sequence[Job]) -> list[JobOut]:
    asset_ids = {j.asset_id for j in jobs if j.asset_id is not None}
    book_ids = {j.book_id for j in jobs if j.book_id is not None}
    books_by_asset: dict[int, list[Book]] = {}
    if asset_ids:
        for b in session.scalars(
            select(Book).where(Book.asset_id.in_(asset_ids)).order_by(Book.id)
        ):
            books_by_asset.setdefault(b.asset_id, []).append(b)
    named = (
        {b.id: b for b in session.scalars(select(Book).where(Book.id.in_(book_ids)))}
        if book_ids
        else {}
    )
    assets = (
        {a.id: a for a in session.scalars(select(BookAsset).where(BookAsset.id.in_(asset_ids)))}
        if asset_ids
        else {}
    )
    out: list[JobOut] = []
    for j in jobs:
        payload = json.loads(j.payload_json or "{}")
        siblings = books_by_asset.get(j.asset_id or -1, [])
        book = named.get(j.book_id or -1) or (siblings[0] if siblings else None)
        asset = assets.get(j.asset_id or -1)
        out.append(
            JobOut(
                id=j.id,
                type=j.type,
                status=JobStatus(j.status),
                progress=j.progress,
                progress_message=j.progress_message,
                error_message=j.error_message,
                payload=payload,
                asset_id=j.asset_id,
                book_id=book.id if book else j.book_id,
                book_ids=[b.id for b in siblings],
                # Jobs without a book yet (a Discover download) name what they work on.
                title=book.title
                if book
                else (asset.original_filename if asset else _text(payload.get("title"))),
                author=book.author if book else _text(payload.get("author")),
                format=asset.original_format if asset else _text(payload.get("format")),
                attempts=j.attempts,
                cancel_requested=j.cancel_requested,
                created_at=j.created_at,
                started_at=j.started_at,
                finished_at=j.finished_at,
            )
        )
    return out


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def list_jobs(
    session: Session,
    *,
    statuses: list[JobStatus] | None = None,
    book_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> JobPage:
    stmt = select(Job)
    if statuses:
        stmt = stmt.where(Job.status.in_([s.value for s in statuses]))
    if book_id is not None:
        asset_id = session.scalar(select(Book.asset_id).where(Book.id == book_id))
        stmt = stmt.where(Job.asset_id == asset_id) if asset_id is not None else stmt.where(False)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    active = (
        session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status.in_([s.value for s in ACTIVE_JOB_STATUSES]))
        )
        or 0
    )
    # Running first, then queued (oldest first, i.e. queue order), then the rest newest first.
    rank = case((Job.status == JobStatus.running, 0), (Job.status == JobStatus.queued, 1), else_=2)
    queue_order = case((Job.status == JobStatus.queued, Job.created_at), else_=None)
    recent = func.coalesce(Job.finished_at, Job.started_at, Job.created_at).desc()
    rows = session.scalars(
        stmt.order_by(rank, queue_order.asc(), recent, Job.id.desc()).offset(offset).limit(limit)
    ).all()
    return JobPage(items=_serialize(session, rows), total=total, active=active)


def detail(session: Session, job_id: int) -> JobDetail:
    job = get(session, job_id)
    (out,) = _serialize(session, [job])
    result = json.loads(job.result_json) if job.result_json else None
    return JobDetail(**out.model_dump(), log_text=job.log_text, result=result)


def retry(session: Session, worker: Worker, job_id: int) -> Job:
    job = get(session, job_id)
    if job.status not in (JobStatus.failed, JobStatus.cancelled):
        raise Invalid("Only failed or cancelled jobs can be retried")
    if job.asset_id is not None and (other := active_for_asset(session, job.asset_id, job.type)):
        raise Conflict(f"Another {job.type} job for this book is already queued (#{other.id})")
    if job.asset_id is None and job.type == "convert":
        raise Invalid("The book for this job no longer exists")
    job.status = JobStatus.queued
    job.progress = 0.0
    job.progress_message = None
    job.error_message = None
    job.cancel_requested = False
    job.attempts = 0
    job.started_at = None
    job.finished_at = None
    job.created_at = utcnow()  # back of the queue
    append_log(session, job.id, "queue", "— Retry —")
    handler = worker.handlers.get(job.type)
    if handler is not None:
        handler.on_enqueue(session, job)
    session.commit()
    worker.wake()
    return job


def cancel(session: Session, worker: Worker, job_id: int) -> Job:
    job = get(session, job_id)
    if job.status == JobStatus.queued:
        job.status = JobStatus.cancelled
        job.finished_at = utcnow()
        job.cancel_requested = True
        append_log(session, job.id, "queue", "Removed from the queue")
        session.commit()
        worker.finalize_now(session, job)
    elif job.status == JobStatus.running:
        job.cancel_requested = True
        append_log(session, job.id, "queue", "Cancel requested")
        session.commit()
        worker.request_cancel(job.id)
    else:
        raise Invalid("This job has already finished")
    return job


def cancel_queued(session: Session, job: Job, reason: str) -> None:
    """Take a queued job out of the queue (in the caller's transaction)."""
    job.status = JobStatus.cancelled
    job.finished_at = utcnow()
    job.cancel_requested = True
    append_log(session, job.id, "queue", reason)


def cancel_for_books(session: Session, worker: Worker | None, book_ids: Sequence[int]) -> None:
    """Stop queued/running book-scoped jobs when books are moved to trash.

    Asset-wide ``convert`` jobs are left alone here and handled by :func:`cancel_for_assets`
    once no active book references the asset.
    """
    if not book_ids:
        return
    for job in session.scalars(
        select(Job).where(
            Job.book_id.in_(list(book_ids)),
            Job.type != "convert",
            Job.status.in_([s.value for s in ACTIVE_JOB_STATUSES]),
        )
    ):
        job.cancel_requested = True
        if job.status == JobStatus.queued:
            job.status = JobStatus.cancelled
            job.finished_at = utcnow()
        append_log(session, job.id, "queue", "Cancelled: the book was deleted")
        if worker is not None:
            worker.request_cancel(job.id)


def cancel_for_assets(session: Session, worker: Worker | None, asset_ids: Sequence[int]) -> None:
    """Stop queued/running jobs for assets that are about to be deleted.

    Running jobs notice ``cancel_requested`` within a second even without ``worker``.
    """
    if not asset_ids:
        return
    for job in session.scalars(
        select(Job).where(
            Job.asset_id.in_(list(asset_ids)),
            Job.status.in_([s.value for s in ACTIVE_JOB_STATUSES]),
        )
    ):
        job.cancel_requested = True
        if job.status == JobStatus.queued:
            job.status = JobStatus.cancelled
            job.finished_at = utcnow()
        append_log(session, job.id, "queue", "Cancelled: the book was deleted")
        if worker is not None:
            worker.request_cancel(job.id)
