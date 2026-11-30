"""Metadata & cover jobs (SPEC §3.4). Request handlers only enqueue these (AGENTS.md invariant 4).

* ``enrich`` — read the file's own metadata and cover, clean the filename, optionally ask the
  Text model, look the book up with the enabled providers, rank the candidates and store them on
  the job (``result``). With ``auto_apply`` a confident match is applied straight away; with
  ``apply_isbn_match`` only a record carrying the book's own ISBN is. Fields are
  only filled or improved according to their source rank (``metadata.fields``), so nothing the
  operator typed is overwritten.
* ``cover`` — download an image URL, normalize it into ``cover.webp``.
* ``writeback`` — embed the book's current metadata and cover into ``book.epub`` (sanitized).

``enrich`` and ``cover`` write back on their own when they changed something.
"""

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.db import Database
from app.models import Book, BookAsset, Job, utcnow
from app.schemas import ACTIVE_JOB_STATUSES, EnrichApply, EnrichRequest, JobStatus
from app.services import covers, search
from app.services import jobs as job_service
from app.services import settings as settings_service
from app.services.converter.llm import LLMFactory, TokenBudget
from app.services.errors import Conflict, Invalid
from app.services.job_base import JobContext, JobError
from app.services.metadata import embedded, inference
from app.services.metadata.fields import (
    FIELDS,
    Metadata,
    apply_auto,
    apply_chosen,
    isbn13,
    read_sources,
)
from app.services.metadata.filename import parse_filename
from app.services.metadata.http import FetchError, PoliteClient, ProviderUnavailable, purge_expired
from app.services.metadata.providers import PROVIDERS, Candidate, Query
from app.services.metadata.scoring import (
    CONFIDENT,
    EDITION_FIELDS,
    confident,
    isbn_match,
    rank_candidates,
)
from app.services.metadata.writeback import asset_lock, write_back
from app.services.sanitizer import SanitizeError
from app.services.storage import Storage
from app.services.worker import Worker

logger = logging.getLogger("alexandria.enrich")

ENRICH, COVER, WRITEBACK = "enrich", "cover", "writeback"
JOB_TYPES = (ENRICH, COVER, WRITEBACK)
EPUB_NAME = "book.epub"
# Fields that show up inside the EPUB; editing one of them queues a write-back.
EPUB_FIELDS = frozenset(FIELDS)
PER_PROVIDER = 3


# --- Enqueueing (inside the request's transaction) -----------------------------------------


def _active(
    session: Session, job_type: str, *, book_id: int | None = None, asset_id: int | None = None
) -> Job | None:
    stmt = select(Job).where(Job.type == job_type, Job.status.in_(list(ACTIVE_JOB_STATUSES)))
    if book_id is not None:
        stmt = stmt.where(Job.book_id == book_id)
    if asset_id is not None:
        stmt = stmt.where(Job.asset_id == asset_id)
    return session.scalar(stmt.order_by(Job.id.desc()).limit(1))


def enqueue_enrich(
    session: Session, worker: Worker, book: Book, request: EnrichRequest | None = None
) -> Job:
    request = request or EnrichRequest()
    active = _active(session, ENRICH, book_id=book.id)
    if active is not None:
        if active.status == JobStatus.queued and not request.auto_apply:
            # A newer manual lookup replaces a queued one (e.g. "Search again").
            active.payload_json = json.dumps(_payload(request), ensure_ascii=False)
            return active
        raise Conflict("Metadata for this book is already being looked up")
    return job_service.enqueue(
        session, worker, ENRICH, asset_id=book.asset_id, book_id=book.id, payload=_payload(request)
    )


def _payload(request: EnrichRequest) -> dict[str, object]:
    payload: dict[str, object] = {
        "lookup": request.lookup,
        "auto_apply": request.auto_apply,
        "apply_isbn_match": request.apply_isbn_match,
    }
    if request.query and request.query.strip():
        payload["query"] = request.query.strip()
    return payload


def enqueue_writeback(session: Session, worker: Worker, book: Book) -> Job | None:
    """Queue embedding ``book``'s metadata into the shared EPUB (once per asset at a time)."""
    if not book.asset.epub_ready:
        return None
    queued = session.scalar(
        select(Job).where(
            Job.type == WRITEBACK, Job.asset_id == book.asset_id, Job.status == JobStatus.queued
        )
    )
    if queued is not None:
        queued.book_id = book.id  # last writer wins
        return queued
    return job_service.enqueue(session, worker, WRITEBACK, asset_id=book.asset_id, book_id=book.id)


def enqueue_cover_url(
    session: Session, worker: Worker, book: Book, url: str, *, source: str = "url"
) -> Job:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        raise Invalid("Paste a link that starts with http:// or https://")
    return job_service.enqueue(
        session,
        worker,
        COVER,
        asset_id=book.asset_id,
        book_id=book.id,
        payload={"url": url, "source": source},
    )


def apply_candidate(session: Session, worker: Worker, book: Book, req: EnrichApply) -> Job | None:
    """Apply the operator's picks now (a DB write) and queue the cover download / write-back."""
    values = req.fields.model_dump(exclude_unset=True)
    if "title" in values and not (values["title"] or "").strip():
        raise Invalid("Title must not be blank")
    if values.get("isbn"):
        values["isbn"] = isbn13(values["isbn"]) or values["isbn"].strip()
    source = (req.provider or "").strip()[:32]
    apply_chosen(book, values, source)
    book.updated_at = utcnow()
    session.flush()
    search.index_books(session, [book.id])
    if req.cover_url:
        return enqueue_cover_url(session, worker, book, req.cover_url, source=f"applied:{source}")
    return enqueue_writeback(session, worker, book)


# --- The handler ---------------------------------------------------------------------------


@dataclass
class _Snapshot:
    book_id: int
    asset_id: int
    sha: str
    fmt: str
    filename: str
    epub_ready: bool
    library_id: int


class EnrichHandler:
    """Runs ``enrich``, ``cover`` and ``writeback`` jobs (registered for all three types)."""

    def __init__(
        self,
        db: Database,
        storage: Storage,
        settings: Settings,
        box: SecretBox,
        llm_factory: LLMFactory,
        http: PoliteClient,
    ) -> None:
        self.db = db
        self.storage = storage
        self.settings = settings
        self.box = box
        self.llm_factory = llm_factory
        self.http = http
        self.providers = PROVIDERS

    def on_enqueue(self, session: Session, job: Job) -> None:
        pass

    def finalize(self, session: Session, job: Job, status: JobStatus) -> None:
        pass

    def run(self, ctx: JobContext) -> None:
        with self.db.sessionmaker() as s:
            job = s.get(Job, ctx.job_id)
            book = s.get(Book, job.book_id) if job and job.book_id else None
            if job is None or book is None or book.deleted_at is not None:
                raise JobError("The book was deleted")
            job_type = job.type
            snap = _Snapshot(
                book_id=book.id,
                asset_id=book.asset_id,
                sha=book.asset.original_sha256,
                fmt=book.asset.original_format,
                filename=book.asset.original_filename,
                epub_ready=book.asset.epub_ready,
                library_id=book.library_id,
            )
        if job_type == ENRICH:
            self._enrich(ctx, snap)
        elif job_type == COVER:
            self._cover(ctx, snap)
        else:
            self._writeback(ctx, snap)

    # --- enrich -------------------------------------------------------------------------------

    def _read_file(self, ctx: JobContext, snap: _Snapshot) -> embedded.Embedded:
        ctx.progress(0.05, "Reading the file")
        found = embedded.extract(self.storage.original_path(snap.sha, snap.fmt), snap.fmt)
        epub = self.storage.asset_dir(snap.sha) / EPUB_NAME
        if snap.epub_ready and snap.fmt != "epub" and epub.exists():
            from_epub = embedded.extract(epub, "epub")
            # The AI converter puts a rendered first page into the EPUB: still a generated cover.
            from_epub.cover_generated = snap.fmt == "pdf"
            found = found.merged(from_epub)
        fields = ", ".join(sorted(found.meta.to_dict())) or "nothing"
        cover = (
            "a rendered first page"
            if found.cover_generated
            else "a cover"
            if found.cover
            else "no cover"
        )
        ctx.log("embedded", f"{snap.fmt.upper()} metadata: {fields}; {cover}")
        return found

    def _infer(self, ctx: JobContext, snap: _Snapshot, found: embedded.Embedded) -> Metadata:
        with self.db.sessionmaker() as s:
            prefs = settings_service.metadata_settings(s)
            try:
                profile = (
                    settings_service.ai_profile(s, self.box, "text") if prefs.ai_cleanup else None
                )
            except Exception:
                profile = None
                ctx.log("ai", "The text model's API key cannot be read; skipped the AI clean-up")
        if profile is None or (found.meta.title and found.meta.author):
            return Metadata()
        ctx.progress(0.15, "Asking the text model")
        try:
            llm = self.llm_factory(profile)
            guess = inference.infer(
                llm,
                TokenBudget(20_000),
                filename=snap.filename,
                embedded=found.meta,
                opening=found.text,
            )
        except JobError as exc:
            ctx.log("ai", f"skipped: {exc}")
            return Metadata()
        ctx.log("ai", f"{profile.model}: {', '.join(sorted(guess.to_dict())) or 'nothing usable'}")
        return guess

    def _lookup(self, ctx: JobContext, query: Query) -> tuple[list[Candidate], dict[str, str]]:
        with self.db.sessionmaker() as s:
            enabled = settings_service.metadata_settings(s).providers
        names = [n for n in self.providers if enabled.get(n)]
        outcomes: dict[str, str] = {}
        found: list[Candidate] = []
        if not names:
            ctx.log("lookup", "No providers are turned on (Settings → Metadata)")
            return [], outcomes
        ctx.log("lookup", f"Looking up {query.isbn or query.text()!r} in {', '.join(names)}")
        for i, name in enumerate(names):
            ctx.check()
            provider = self.providers[name]
            ctx.progress(0.25 + 0.55 * i / len(names), f"Asking {provider.label}")
            try:
                results = provider.search(self.http, query, PER_PROVIDER)
            except ProviderUnavailable as exc:
                outcomes[name] = f"unavailable: {exc}"
                ctx.log("lookup", f"{provider.label}: {exc}; skipped")
                continue
            except Exception as exc:  # a parser bug in one provider must not fail the job
                logger.exception("provider %s failed", name)
                outcomes[name] = "error"
                ctx.log(
                    "lookup", f"{provider.label}: unexpected error ({type(exc).__name__}); skipped"
                )
                continue
            outcomes[name] = f"{len(results)} found"
            ctx.log("lookup", f"{provider.label}: {len(results)} found")
            found.extend(results)
        return rank_candidates(query, found, per_provider=PER_PROVIDER), outcomes

    def _enrich(self, ctx: JobContext, snap: _Snapshot) -> None:
        purge_expired(self.db)
        found = self._read_file(ctx, snap)
        guess = parse_filename(snap.filename)
        from_name = Metadata(
            title=guess.title,
            author=guess.author,
            series=guess.series,
            series_index=guess.series_index,
            published_year=guess.year,
        )
        ai = self._infer(ctx, snap, found)
        ctx.check()

        normalized: covers.NormalizedCover | None = None
        cover_source = "generated" if found.cover_generated else "embedded"
        if found.cover:
            try:
                normalized = covers.normalize(found.cover)
            except covers.CoverError as exc:
                ctx.log("cover", f"embedded cover unusable: {exc}")

        # Apply what the file says first, so the lookup searches for the right book.
        with self.db.sessionmaker() as s:
            book = s.get(Book, snap.book_id)
            if book is None or book.deleted_at is not None:
                raise JobError("The book was deleted")
            changed = apply_auto(book, from_name, "filename")
            changed += apply_auto(book, ai, "ai")
            changed += apply_auto(book, found.meta, "embedded")
            cover_changed = False
            if (
                normalized
                and covers.can_replace(book.asset, cover_source)
                and book.asset.cover_version != normalized.version
            ):
                covers.install(self.storage, book.asset, normalized, cover_source)
                cover_changed = True
            query = Query(
                title=book.title, author=book.author, isbn=isbn13(book.isbn), language=book.language
            )
            if changed:
                book.updated_at = utcnow()
                s.flush()
                search.index_books(s, [book.id])
            s.commit()
        if changed or cover_changed:
            ctx.log("apply", f"from the file: {', '.join(sorted(set(changed))) or 'cover'}")

        result: dict[str, object] = {"candidates": [], "providers": {}, "applied": None}
        if ctx.payload.get("lookup", True):
            # A record is "the same edition" only if it carries the book's own ISBN, not one the
            # operator typed into "Search again".
            book_query = query
            text = str(ctx.payload.get("query") or "").strip()
            if text:
                isbn = isbn13(text)
                query = Query(title=None if isbn else text, isbn=isbn, language=query.language)
            result["query"] = {"title": query.title, "author": query.author, "isbn": query.isbn}
            candidates, outcomes = self._lookup(ctx, query)
            result["candidates"] = [c.to_dict() for c in candidates]
            result["providers"] = outcomes
            ctx.progress(0.85, f"{len(candidates)} candidates")
            best = confident(candidates)
            if best is not None and not ctx.payload.get("auto_apply"):
                wants_isbn = ctx.payload.get("apply_isbn_match")
                best = next((c for c in candidates if isbn_match(book_query, c)), None)
                best = best if wants_isbn and best is not None and best.score >= CONFIDENT else None
            if best is not None:
                same_edition = isbn_match(book_query, best)
                applied, got_cover = self._auto_apply(ctx, snap, best, candidates, same_edition)
                result["applied"] = best.provider
                result["applied_label"] = best.provider_label
                result["applied_fields"] = applied + (["cover"] if got_cover else [])
                changed += applied
                cover_changed = cover_changed or got_cover
        self._save_result(ctx, result)

        with self.db.sessionmaker() as s:
            s.execute(update(Book).where(Book.id == snap.book_id).values(enriched_at=utcnow()))
            s.commit()
        if changed or cover_changed:
            self._writeback(ctx, snap)
        else:
            ctx.log("done", "Nothing to change")

    def _auto_apply(
        self,
        ctx: JobContext,
        snap: _Snapshot,
        best: Candidate,
        candidates: list[Candidate],
        same_edition: bool,
    ) -> tuple[list[str], bool]:
        source = f"provider:{best.provider}"
        meta = best.meta
        if not same_edition:
            # Matched by title and author only: the edition (ISBN, publisher, year) is unknown.
            meta = Metadata(**{k: v for k, v in meta.to_dict().items() if k not in EDITION_FIELDS})
        with self.db.sessionmaker() as s:
            book = s.get(Book, snap.book_id)
            if book is None or book.deleted_at is not None:
                raise JobError("The book was deleted")
            changed = apply_auto(book, meta, source)
            if changed:
                book.updated_at = utcnow()
                s.flush()
                search.index_books(s, [book.id])
            wants_cover = covers.can_replace(book.asset, "provider")
            s.commit()
        ctx.log(
            "apply",
            f"{best.provider_label} ({best.score:.2f}): {', '.join(changed) or 'no new fields'}",
        )
        got_cover = False
        if wants_cover:
            urls = [best.cover_url] + [
                c.cover_url for c in candidates if c is not best and c.score >= CONFIDENT
            ]
            for url in [u for u in urls if u]:
                ctx.check()
                try:
                    got_cover = self._install_cover_from(url, snap, "provider")
                    ctx.log("cover", f"cover from {url}" if got_cover else "same cover as before")
                    break
                except (FetchError, covers.CoverError) as exc:
                    ctx.log("cover", f"{url}: {exc}")
        return changed, got_cover

    def _save_result(self, ctx: JobContext, result: dict[str, object]) -> None:
        with self.db.sessionmaker() as s:
            s.execute(
                update(Job)
                .where(Job.id == ctx.job_id)
                .values(result_json=json.dumps(result, ensure_ascii=False))
            )
            s.commit()

    # --- cover --------------------------------------------------------------------------------

    def _install_cover_from(self, url: str, snap: _Snapshot, source: str) -> bool:
        """Download and install a cover; False when it is the image the book already has."""
        data = self.http.get_image(url)
        normalized = covers.normalize(data)
        with self.db.sessionmaker() as s:
            asset = s.get(BookAsset, snap.asset_id)
            if asset is None:
                raise JobError("The book was deleted")
            if asset.cover_version == normalized.version:
                # Same image: only record a stronger source (e.g. the operator picked it).
                if covers.can_replace(asset, source):
                    asset.cover_source = source[:32]
                    s.commit()
                return False
            covers.install(self.storage, asset, normalized, source)
            s.execute(
                update(Book).where(Book.asset_id == snap.asset_id).values(updated_at=utcnow())
            )
            s.commit()
        return True

    def _cover(self, ctx: JobContext, snap: _Snapshot) -> None:
        url = str(ctx.payload.get("url") or "")
        source = str(ctx.payload.get("source") or "url")
        ctx.progress(0.1, "Downloading the image")
        ctx.log("cover", url)
        try:
            changed = self._install_cover_from(url, snap, source)
        except (FetchError, covers.CoverError) as exc:
            raise JobError(str(exc)) from exc
        if not changed:
            ctx.log("cover", "This is already the book's cover")
            return
        ctx.log("cover", "cover.webp saved")
        self._writeback(ctx, snap)

    # --- write-back ---------------------------------------------------------------------------

    def current(self, session: Session, book: Book) -> tuple[Metadata, bytes | None]:
        meta = Metadata(**{name: getattr(book, name) for name in FIELDS})
        webp = covers.read(self.storage, book.asset)
        return meta, covers.as_jpeg(webp) if webp else None

    def embed_into(self, book_id: int, src: Path, dst: Path, log: object = None) -> bool:
        """Write ``book_id``'s metadata into a new EPUB (used by conversion before install)."""
        with self.db.sessionmaker() as s:
            book = s.get(Book, book_id)
            if book is None:
                return False
            sources = read_sources(book.metadata_sources)
            meta, cover = self.current(s, book)
            sha = book.asset.original_sha256
        if not cover and all(v.startswith("filename") for v in sources.values()):
            return False  # nothing better than what the conversion already wrote
        write_back(src, dst, meta, cover, identifier=sha, log=log)  # type: ignore[arg-type]
        return True

    def _writeback(self, ctx: JobContext, snap: _Snapshot) -> None:
        with self.db.sessionmaker() as s:
            book = s.get(Book, snap.book_id)
            if book is None or book.deleted_at is not None:
                raise JobError("The book was deleted")
            if not book.asset.epub_ready:
                ctx.log("epub", "No EPUB yet; metadata goes in when it is converted")
                return
            meta, cover = self.current(s, book)
        ctx.check()
        ctx.progress(0.9, "Writing metadata into the EPUB")
        epub = self.storage.asset_dir(snap.sha) / EPUB_NAME
        staged = ctx.work_dir / EPUB_NAME
        with asset_lock(snap.asset_id):
            if not epub.exists():
                raise JobError("book.epub is missing on disk; reconvert the book")
            try:
                write_back(
                    epub,
                    staged,
                    meta,
                    cover,
                    identifier=snap.sha,
                    log=lambda m: ctx.log("sanitize", m),
                )
            except (SanitizeError, ValueError, OSError) as exc:
                raise JobError(f"Could not write metadata into the EPUB: {exc}") from exc
            staged.chmod(0o644)
            os.replace(staged, epub)
            size = epub.stat().st_size
        with self.db.sessionmaker() as s:
            s.execute(
                update(BookAsset).where(BookAsset.id == snap.asset_id).values(epub_size_bytes=size)
            )
            s.commit()
        ctx.log("epub", f"book.epub updated ({size / 1024:,.0f} KB)")
