"""Kindle targets, delivery history and the ``send`` job (SPEC §3.7).

Request handlers only check what they can answer at once (an EPUB exists, SMTP and a target are
set up) and enqueue; the job does the rest (AGENTS.md invariant 4):

1. writes the **sending** book's metadata and cover into a temporary copy of ``book.epub``
   (``metadata.writeback.write_back``, which runs the sanitizer), because ``book.epub`` is
   shared by every library holding the file and carries whichever metadata was written last;
2. checks the copy against the size limit and, if allowed, shrinks its images to fit;
3. mails it over SMTP and records the attempt in ``send_logs``.

Every attempt that reaches the job is logged: ``sent`` from ``run``, ``failed`` from ``finalize``.
"""

import json
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import SecretBox, SecretError
from app.core.db import Database
from app.models import Book, Job, KindleTarget, Library, SendLog
from app.schemas import (
    ACTIVE_JOB_STATUSES,
    JobStatus,
    KindleTargetCreate,
    KindleTargetOut,
    KindleTargetUpdate,
    LibraryBrief,
    SendBadge,
    SendLogOut,
    SendLogPage,
)
from app.services import covers, kindle
from app.services import jobs as job_service
from app.services import settings as settings_service
from app.services.errors import Conflict, Invalid, NotFound
from app.services.job_base import JobContext, JobError
from app.services.metadata.fields import FIELDS, Metadata
from app.services.metadata.writeback import asset_lock, write_back
from app.services.sanitizer import SanitizeError
from app.services.storage import Storage
from app.services.worker import Worker

SEND = "send"
EPUB_NAME = "book.epub"


# --- Targets -------------------------------------------------------------------------------


def get_target(session: Session, target_id: int) -> KindleTarget:
    target = session.get(KindleTarget, target_id)
    if target is None:
        raise NotFound("Kindle not found")
    return target


def _email_taken(session: Session, email: str, exclude_id: int | None = None) -> bool:
    stmt = select(KindleTarget.id).where(func.lower(KindleTarget.email) == email.lower())
    if exclude_id is not None:
        stmt = stmt.where(KindleTarget.id != exclude_id)
    return session.scalar(stmt) is not None


def create_target(session: Session, data: KindleTargetCreate) -> KindleTarget:
    if _email_taken(session, data.email):
        raise Conflict("A Kindle with this address already exists")
    target = KindleTarget(name=data.name, email=data.email)
    session.add(target)
    session.flush()
    # The first Kindle becomes the default of every library that has none yet.
    for lib in session.scalars(select(Library).where(Library.default_kindle_target_id.is_(None))):
        lib.default_kindle_target_id = target.id
    session.commit()
    return target


def update_target(session: Session, target_id: int, data: KindleTargetUpdate) -> KindleTarget:
    target = get_target(session, target_id)
    if data.email is not None:
        if _email_taken(session, data.email, exclude_id=target.id):
            raise Conflict("A Kindle with this address already exists")
        target.email = data.email
    if data.name is not None:
        target.name = data.name
    session.commit()
    return target


def delete_target(session: Session, target_id: int) -> None:
    """History stays (``send_logs.recipient``); libraries lose it as their default."""
    target = get_target(session, target_id)
    for job in session.scalars(select(Job).where(Job.type == SEND, Job.status == JobStatus.queued)):
        if json.loads(job.payload_json or "{}").get("kindle_target_id") == target.id:
            job_service.cancel_queued(session, job, "Cancelled: the Kindle was removed")
    session.delete(target)
    session.commit()


def _log_out(log: SendLog, book: Book, target: KindleTarget | None) -> SendLogOut:
    return SendLogOut(
        id=log.id,
        book_id=log.book_id,
        book_title=book.title,
        library_id=book.library_id,
        kindle_target_id=log.kindle_target_id,
        target_name=target.name if target else None,
        recipient=log.recipient or (target.email if target else None),
        sent_at=log.sent_at,
        file_size_bytes=log.file_size_bytes,
        status=log.status,
        error_message=log.error_message,
        compressed=log.compressed,
        job_id=log.job_id,
    )


def list_targets(session: Session) -> list[KindleTargetOut]:
    targets = list(session.scalars(select(KindleTarget).order_by(KindleTarget.created_at)))
    libs = list(session.scalars(select(Library).order_by(Library.name)))
    latest = (
        select(SendLog.kindle_target_id, func.max(SendLog.id).label("id"))
        .group_by(SendLog.kindle_target_id)
        .subquery()
    )
    rows = session.execute(
        select(SendLog, Book).join(latest, latest.c.id == SendLog.id).join(Book)
    ).all()
    last = {log.kindle_target_id: (log, book) for log, book in rows}
    out = []
    for t in targets:
        entry = last.get(t.id)
        out.append(
            KindleTargetOut(
                id=t.id,
                name=t.name,
                email=t.email,
                created_at=t.created_at,
                default_for=[
                    LibraryBrief(id=lib.id, name=lib.name, slug=lib.slug)
                    for lib in libs
                    if lib.default_kindle_target_id == t.id
                ],
                last_send=_log_out(entry[0], entry[1], t) if entry else None,
            )
        )
    return out


def target_out(session: Session, target: KindleTarget) -> KindleTargetOut:
    return next(t for t in list_targets(session) if t.id == target.id)


# --- History -------------------------------------------------------------------------------


def list_logs(
    session: Session,
    *,
    book_id: int | None = None,
    kindle_target_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> SendLogPage:
    stmt = select(SendLog, Book, KindleTarget).join(Book).outerjoin(KindleTarget)
    if book_id is not None:
        stmt = stmt.where(SendLog.book_id == book_id)
    if kindle_target_id is not None:
        stmt = stmt.where(SendLog.kindle_target_id == kindle_target_id)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.execute(
        stmt.order_by(SendLog.sent_at.desc(), SendLog.id.desc()).offset(offset).limit(limit)
    ).all()
    return SendLogPage(items=[_log_out(log, b, t) for log, b, t in rows], total=total)


def badges(session: Session, book_ids: Sequence[int]) -> dict[int, list[SendBadge]]:
    """Latest attempt per (book, Kindle), newest first: the badges on covers and the book page."""
    if not book_ids:
        return {}
    latest = (
        select(func.max(SendLog.id).label("id"))
        .where(SendLog.book_id.in_(list(book_ids)))
        .group_by(SendLog.book_id, SendLog.kindle_target_id)
        .subquery()
    )
    rows = session.execute(
        select(SendLog, KindleTarget.name)
        .join(latest, latest.c.id == SendLog.id)
        .outerjoin(KindleTarget, KindleTarget.id == SendLog.kindle_target_id)
        .order_by(SendLog.sent_at.desc(), SendLog.id.desc())
    ).all()
    out: dict[int, list[SendBadge]] = {}
    for log, name in rows:
        out.setdefault(log.book_id, []).append(
            SendBadge(
                kindle_target_id=log.kindle_target_id,
                target_name=name or log.recipient,
                status=log.status,
                sent_at=log.sent_at,
            )
        )
    return out


# --- Enqueueing ----------------------------------------------------------------------------


def preflight_common(
    session: Session, box: SecretBox, library_id: int, kindle_target_id: int | None
) -> KindleTarget:
    """Checks shared by every book in a request: a Kindle and a usable SMTP transport."""
    if kindle_target_id is None:
        lib = session.get(Library, library_id)
        kindle_target_id = lib.default_kindle_target_id if lib else None
        if kindle_target_id is None:
            raise Invalid("Choose a Kindle; this library has no default one")
    target = get_target(session, kindle_target_id)
    try:
        smtp = settings_service.smtp_config(session, box)
    except SecretError as exc:
        raise Conflict(
            "The SMTP password can't be read any more; enter it again in Settings"
        ) from exc
    if smtp is None:
        raise Conflict("Set up sending email (SMTP) in Settings first")
    return target


def preflight(
    session: Session, box: SecretBox, book: Book, kindle_target_id: int | None
) -> KindleTarget:
    """What can be checked in the request. Raises ``ServiceError`` with an operator message."""
    target = preflight_common(session, box, book.library_id, kindle_target_id)
    if not book.asset.epub_ready:
        if book.conversion_status in ("queued", "converting"):
            raise Conflict("Still converting; send it once the EPUB is ready")
        raise Conflict("There is no EPUB yet; convert the book first")
    return target


def enqueue_send(
    session: Session,
    worker: Worker,
    box: SecretBox,
    book: Book,
    kindle_target_id: int | None,
    *,
    compress_if_needed: bool = False,
) -> Job:
    target = preflight(session, box, book, kindle_target_id)
    for job in session.scalars(
        select(Job).where(
            Job.type == SEND,
            Job.book_id == book.id,
            Job.status.in_(list(ACTIVE_JOB_STATUSES)),
        )
    ):
        if json.loads(job.payload_json or "{}").get("kindle_target_id") == target.id:
            raise Conflict(f"Already on its way to {target.name}")
    return job_service.enqueue(
        session,
        worker,
        SEND,
        asset_id=book.asset_id,
        book_id=book.id,
        payload={
            "kindle_target_id": target.id,
            "target_name": target.name,
            "recipient": target.email,
            "compress_if_needed": compress_if_needed,
        },
    )


# --- The handler ---------------------------------------------------------------------------


class SendHandler:
    """Runs ``send`` jobs. Tests replace ``smtp_factory`` with a fake ``smtplib.SMTP``."""

    def __init__(self, db: Database, storage: Storage, settings: Settings, box: SecretBox) -> None:
        self.db = db
        self.storage = storage
        self.settings = settings
        self.box = box
        self.smtp_factory: kindle.SMTPFactory = kindle.default_smtp_factory

    def on_enqueue(self, session: Session, job: Job) -> None:
        pass

    def finalize(self, session: Session, job: Job, status: JobStatus) -> None:
        if status != JobStatus.failed or job.book_id is None:
            return
        if session.get(Book, job.book_id) is None:
            return
        payload = json.loads(job.payload_json or "{}")
        result = json.loads(job.result_json or "{}")
        target_id = payload.get("kindle_target_id")
        exists = target_id is not None and session.get(KindleTarget, target_id) is not None
        session.add(
            SendLog(
                book_id=job.book_id,
                kindle_target_id=target_id if exists else None,
                recipient=payload.get("recipient"),
                file_size_bytes=result.get("file_size_bytes"),
                status="failed",
                error_message=job.error_message,
                compressed=bool(result.get("compressed")),
                job_id=job.id,
            )
        )

    def _save_result(self, ctx: JobContext, result: dict[str, object]) -> None:
        with self.db.sessionmaker() as s:
            job = s.get(Job, ctx.job_id)
            if job is not None:
                job.result_json = json.dumps(result, ensure_ascii=False)
                s.commit()

    def run(self, ctx: JobContext) -> None:
        with self.db.sessionmaker() as s:
            job = s.get(Job, ctx.job_id)
            book = s.get(Book, job.book_id) if job and job.book_id else None
            if job is None or book is None or book.deleted_at is not None:
                raise JobError("The book was deleted")
            if s.scalar(
                select(SendLog.id).where(SendLog.job_id == job.id, SendLog.status == "sent")
            ):
                ctx.log("send", "Already delivered before the server restarted; not sending again")
                return
            target_id = ctx.payload.get("kindle_target_id")
            target = s.get(KindleTarget, target_id) if isinstance(target_id, int) else None
            if target is None:
                raise JobError("The Kindle was removed")
            try:
                smtp = settings_service.smtp_config(s, self.box)
            except SecretError as exc:
                raise JobError(
                    "The SMTP password can't be read any more; enter it again in Settings"
                ) from exc
            if smtp is None:
                raise JobError("Sending email (SMTP) is not set up in Settings")
            if not book.asset.epub_ready:
                raise JobError("There is no EPUB yet; convert the book first")
            limit = int(settings_service.kindle_settings(s).size_limit_mb * kindle.MB)
            meta = Metadata(**{name: getattr(book, name) for name in FIELDS})
            webp = covers.read(self.storage, book.asset)
            cover = covers.as_jpeg(webp) if webp else None
            asset_id, sha = book.asset_id, book.asset.original_sha256
            title, author = book.title, book.author
            recipient, target_name = target.email, target.name
            book_id = book.id

        # 1. This library's metadata and cover, in a sanitized copy (book.epub stays as it is).
        ctx.progress(0.1, "Preparing a copy with this library's metadata")
        epub = self.storage.asset_dir(sha) / EPUB_NAME
        copy = ctx.work_dir / "send.epub"
        with asset_lock(asset_id):
            if not epub.exists():
                raise JobError("book.epub is missing on disk; reconvert the book")
            try:
                write_back(
                    epub, copy, meta, cover, identifier=sha, log=lambda m: ctx.log("sanitize", m)
                )
            except (SanitizeError, ValueError, OSError) as exc:
                raise JobError(f"Could not prepare the EPUB: {exc}") from exc
        ctx.check()

        # 2. Size limit, optionally shrinking images.
        size = copy.stat().st_size
        compressed = False
        result: dict[str, object] = {"file_size_bytes": size, "compressed": False}
        self._save_result(ctx, result)
        ctx.log("size", f"{size / kindle.MB:.1f} MB (limit {limit / kindle.MB:g} MB)")
        if size > limit:
            if not ctx.payload.get("compress_if_needed"):
                raise JobError(
                    f"{size / kindle.MB:.1f} MB is over the {limit / kindle.MB:g} MB limit; "
                    "send it again with “Shrink images”"
                )
            ctx.progress(0.35, "Shrinking images to fit")
            smaller = kindle.fit_under(copy, ctx.work_dir, limit, lambda m: ctx.log("compress", m))
            ctx.check()
            new_size = smaller.stat().st_size
            result = {"file_size_bytes": new_size, "compressed": smaller != copy}
            self._save_result(ctx, result)
            if new_size > limit:
                raise JobError(
                    f"Still {new_size / kindle.MB:.1f} MB after shrinking images; "
                    f"the limit is {limit / kindle.MB:g} MB"
                )
            copy, size, compressed = smaller, new_size, smaller != copy

        # 3. Mail it. After this point nothing may raise before the log is written.
        filename = kindle.attachment_name(title, author)
        msg = kindle.build_message(
            sender=smtp.from_email,
            recipient=recipient,
            title=title,
            filename=filename,
            epub=copy.read_bytes(),
        )
        ctx.check()
        ctx.progress(0.7, f"Sending to {target_name}")
        ctx.log("smtp", f"{smtp.host}:{smtp.port} ({smtp.security}) → {recipient}, “{filename}”")
        kindle.deliver(smtp, msg, self.smtp_factory)
        with self.db.sessionmaker() as s:
            s.add(
                SendLog(
                    book_id=book_id,
                    kindle_target_id=target_id,
                    recipient=recipient,
                    file_size_bytes=size,
                    status="sent",
                    compressed=compressed,
                    job_id=ctx.job_id,
                )
            )
            job = s.get(Job, ctx.job_id)
            if job is not None:
                job.result_json = json.dumps(
                    {**result, "recipient": recipient, "filename": filename}, ensure_ascii=False
                )
            s.commit()
        ctx.log("send", f"Sent to {target_name}")
