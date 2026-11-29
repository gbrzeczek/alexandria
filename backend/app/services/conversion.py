"""The ``convert`` job: original → ``book.epub`` (SPEC §3.3).

Routing by original format (``mode=auto``):

* ``.epub`` → EPUB sanitizer only;
* ``.mobi .azw3 .fb2 .docx .rtf .txt`` → Calibre, then the sanitizer;
* ``.pdf`` → BYOK AI structured pipeline (Mode A), then the sanitizer. Mode B (agentic rescue) is
  only ever started by hand.

``original.<ext>`` is only read. The new EPUB is written in the job's work directory and moved into
place atomically, so an existing ``book.epub`` stays until its replacement is ready.

``books.conversion_status`` mirrors the asset's state for every library that holds it:
``pending`` → ``queued`` → ``converting`` → ``ready`` | ``failed``.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.db import Database
from app.models import Book, BookAsset, Job, utcnow
from app.schemas import ConvertMode, ConvertRequest, JobStatus
from app.services import jobs as job_service
from app.services import settings as settings_service
from app.services.converter import CALIBRE_FORMATS, agentic, calibre, pdf_structured
from app.services.converter.llm import ChatClient, LLMFactory, TokenBudget
from app.services.errors import Conflict, Invalid
from app.services.job_base import JobContext, JobError
from app.services.metadata.writeback import asset_lock
from app.services.sanitizer import SanitizeError, sanitize_epub
from app.services.storage import Storage
from app.services.worker import Worker

JOB_TYPE = "convert"
EPUB_NAME = "book.epub"


class ConversionStatus:
    pending = "pending"
    queued = "queued"
    converting = "converting"
    ready = "ready"
    failed = "failed"


MODE_LABELS = {
    ConvertMode.auto: "Automatic",
    ConvertMode.calibre: "Calibre",
    ConvertMode.ai_structured: "AI structured",
    ConvertMode.ai_agentic: "Agentic rescue",
}


def resolve_mode(mode: ConvertMode, fmt: str) -> ConvertMode:
    """The concrete method for a request, or ``Invalid`` when it does not fit the format."""
    if mode == ConvertMode.auto:
        if fmt == "pdf":
            return ConvertMode.ai_structured
        return ConvertMode.calibre if fmt in CALIBRE_FORMATS else ConvertMode.auto
    if mode == ConvertMode.calibre and fmt not in CALIBRE_FORMATS:
        raise Invalid("Calibre handles MOBI, AZW3, FB2, DOCX, RTF and TXT files")
    if mode in (ConvertMode.ai_structured, ConvertMode.ai_agentic) and fmt != "pdf":
        raise Invalid("AI conversion is for PDF files")
    return mode


def set_asset_status(session: Session, asset_id: int, status: str) -> None:
    session.execute(
        update(Book)
        .where(Book.asset_id == asset_id)
        .values(conversion_status=status, updated_at=utcnow())
    )


def asset_status(session: Session, asset: BookAsset) -> str:
    """Status for a new ``books`` row that joins an existing asset (e.g. upload elsewhere)."""
    current = session.scalar(
        select(Book.conversion_status).where(Book.asset_id == asset.id).limit(1)
    )
    if current:
        return current
    return ConversionStatus.ready if asset.epub_ready else ConversionStatus.pending


def enqueue(
    session: Session,
    worker: Worker,
    asset: BookAsset,
    *,
    book_id: int | None,
    request: ConvertRequest | None = None,
) -> Job:
    """Queue a conversion of ``asset`` in the caller's transaction."""
    request = request or ConvertRequest()
    resolve_mode(request.mode, asset.original_format)
    active = job_service.active_for_asset(session, asset.id, JOB_TYPE)
    if active is not None:
        raise Conflict("This book is already being converted")
    payload: dict[str, object] = {"mode": request.mode.value}
    if request.model:
        payload["model"] = request.model.strip()
    if request.time_limit_minutes:
        payload["time_limit_minutes"] = request.time_limit_minutes
    return job_service.enqueue(
        session, worker, JOB_TYPE, asset_id=asset.id, book_id=book_id, payload=payload
    )


@dataclass
class _Meta:
    title: str
    author: str | None
    language: str | None


class ConvertHandler:
    def __init__(
        self,
        db: Database,
        storage: Storage,
        settings: Settings,
        box: SecretBox,
        llm_factory: LLMFactory,
    ) -> None:
        self.db = db
        self.storage = storage
        self.settings = settings
        self.box = box
        self.llm_factory = llm_factory
        # (book_id, src, dst, log) -> bool: embeds current metadata into a new EPUB (enrichment).
        self.embed_metadata: Callable[..., bool] | None = None

    # --- Handler protocol ---------------------------------------------------------------------

    def on_enqueue(self, session: Session, job: Job) -> None:
        if job.asset_id is not None:
            set_asset_status(session, job.asset_id, ConversionStatus.queued)

    def finalize(self, session: Session, job: Job, status: JobStatus) -> None:
        if job.asset_id is None:
            return
        asset = session.get(BookAsset, job.asset_id)
        if asset is None:
            return
        if status == JobStatus.queued:
            new = ConversionStatus.queued
        elif status == JobStatus.succeeded or asset.epub_ready:
            new = ConversionStatus.ready
        elif status == JobStatus.failed:
            new = ConversionStatus.failed
        else:
            new = ConversionStatus.pending
        set_asset_status(session, asset.id, new)

    def run(self, ctx: JobContext) -> None:
        with self.db.sessionmaker() as s:
            job = s.get(Job, ctx.job_id)
            asset = s.get(BookAsset, job.asset_id) if job and job.asset_id else None
            if asset is None:
                raise JobError("The book was deleted")
            book = s.get(Book, job.book_id) if job and job.book_id else None
            book = book or s.scalar(select(Book).where(Book.asset_id == asset.id).limit(1))
            meta = _Meta(
                title=book.title if book else Path(asset.original_filename).stem,
                author=book.author if book else None,
                language=book.language if book else None,
            )
            sha, fmt, asset_id = asset.original_sha256, asset.original_format, asset.id
            book_id = book.id if book else None
            set_asset_status(s, asset_id, ConversionStatus.converting)
            s.commit()

        src = self.storage.original_path(sha, fmt)
        if not src.exists():
            raise JobError("The original file is missing on disk")
        mode = resolve_mode(ConvertMode(str(ctx.payload.get("mode", "auto"))), fmt)
        ctx.log("route", f"{fmt.upper()} → EPUB · {MODE_LABELS[mode]}")
        ctx.progress(0.02, "Starting")

        if fmt == "epub":
            raw = src
        elif mode == ConvertMode.calibre:
            raw = calibre.convert(
                ctx,
                src,
                fmt,
                binary=self.settings.calibre_bin,
                timeout=self.settings.calibre_timeout_seconds,
            )
        else:
            raw = self._convert_pdf(ctx, src, mode, meta, sha)

        ctx.check()
        ctx.progress(0.92, "Sanitizing")
        staged = ctx.work_dir / EPUB_NAME
        try:
            report = sanitize_epub(
                raw,
                staged,
                title=meta.title,
                author=meta.author,
                language=meta.language,
                identifier=sha,
                log=lambda m: ctx.log("sanitize", m),
            )
        except SanitizeError as exc:
            raise JobError(str(exc)) from exc
        ctx.check()
        if self.embed_metadata is not None and book_id is not None:
            with_meta = ctx.work_dir / "with-metadata.epub"
            try:
                if self.embed_metadata(
                    book_id, staged, with_meta, lambda m: ctx.log("metadata", m)
                ):
                    os.replace(with_meta, staged)
                    ctx.log("metadata", "embedded the book's metadata and cover")
            except Exception as exc:  # metadata is a nicety; the conversion itself succeeded
                ctx.log("metadata", f"could not embed metadata: {exc}")
        self._install(ctx, asset_id, sha, staged, report.language)

    # --- internals ----------------------------------------------------------------------------

    def _client(self, kind: settings_service.AIKind, override: str | None) -> ChatClient | None:
        with self.db.sessionmaker() as s:
            try:
                profile = settings_service.ai_profile(s, self.box, kind)
            except Exception as exc:  # undecryptable key
                raise JobError(
                    f"The {kind} model's API key cannot be read; enter it again"
                ) from exc
        if profile is None:
            return None
        if override:
            profile = settings_service.AIProfile(
                kind=profile.kind,
                base_url=profile.base_url,
                model=override,
                api_key=profile.api_key,
            )
        return self.llm_factory(profile)

    def _convert_pdf(
        self, ctx: JobContext, src: Path, mode: ConvertMode, meta: _Meta, sha: str
    ) -> Path:
        override = str(ctx.payload["model"]) if ctx.payload.get("model") else None
        budget = TokenBudget(self.settings.ai_max_tokens_per_job)
        if mode == ConvertMode.ai_agentic:
            llm = self._client("text", override)
            if llm is not None:
                ctx.log("agent", f"model {llm.model}")
            minutes = ctx.payload.get("time_limit_minutes")
            limit = minutes if isinstance(minutes, int) and minutes > 0 else None
            return agentic.convert(
                ctx,
                src,
                llm=llm,
                budget=budget,
                title=meta.title,
                author=meta.author,
                language=meta.language or "pl",
                max_iterations=self.settings.agentic_max_iterations,
                run_timeout=self.settings.agentic_run_timeout_seconds,
                time_limit_seconds=60 * (limit or self.settings.agentic_default_time_limit_minutes),
            )
        # A model override applies to whichever profile does most of the work: the text model.
        text = self._client("text", override)
        vision = self._client("vision", None)
        names = [f"{c.model} ({k})" for k, c in (("text", text), ("vision", vision)) if c]
        if names:
            ctx.log("models", ", ".join(names))
        return pdf_structured.convert(
            ctx,
            src,
            text_llm=text,
            vision_llm=vision,
            budget=budget,
            title=meta.title,
            author=meta.author,
            language=meta.language,
            identifier=sha,
            chunk_chars=self.settings.ai_text_chunk_chars,
            batch_pages=self.settings.ai_vision_batch_pages,
        )

    def _install(
        self, ctx: JobContext, asset_id: int, sha: str, staged: Path, language: str | None
    ) -> None:
        """Move the sanitized EPUB into the asset directory and mark every book ready."""
        with self.db.sessionmaker() as s:
            asset = s.get(BookAsset, asset_id)
            if asset is None:
                raise JobError("The book was deleted during conversion")
            target = self.storage.asset_dir(sha) / EPUB_NAME
            target.parent.mkdir(parents=True, exist_ok=True)
            staged.chmod(0o644)
            with asset_lock(asset_id):
                os.replace(staged, target)
            asset.epub_ready = True
            asset.epub_size_bytes = target.stat().st_size
            set_asset_status(s, asset_id, ConversionStatus.ready)
            if language:
                s.execute(
                    update(Book)
                    .where(Book.asset_id == asset_id, Book.language.is_(None))
                    .values(language=language[:16])
                )
            s.commit()
        size_kb = target.stat().st_size / 1024
        ctx.log("done", f"book.epub ready ({size_kb:,.0f} KB)")
