"""Book entries: upload with SHA-256 dedupe, listing, copy-to-library, bulk actions.

Assets (``book_assets``) are shared across libraries; ``books`` rows hold per-library state.
An asset's files are only removed once no ``books`` row references it any more.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import BinaryIO

from sqlalchemy import Select, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import SUPPORTED_FORMATS
from app.core.crypto import SecretBox
from app.models import Book, BookAsset, Library, SendLog, utcnow
from app.schemas import (
    AssetOut,
    BookDetail,
    BookOut,
    BookUpdate,
    BulkAction,
    BulkRequest,
    BulkResponse,
    BulkSkip,
    EnrichRequest,
    FolderOut,
    LibraryRef,
    SortField,
    UploadResult,
)
from app.services import clips, conversion, discover, enrichment, search, sending
from app.services import folders as folder_service
from app.services import jobs as job_service
from app.services.errors import Conflict, Invalid, NotFound, NotImplementedYet
from app.services.metadata.fields import (
    Metadata,
    apply_auto,
    dump_sources,
    mark_user,
    read_sources,
)
from app.services.metadata.filename import parse_filename
from app.services.storage import StagedFile, Storage, TooLarge
from app.services.worker import Worker

# Metadata copied when a book is copied into another library.
_COPY_FIELDS = (
    "title",
    "author",
    "series",
    "series_index",
    "language",
    "isbn",
    "published_year",
    "publisher",
    "description",
    "notes",
    "conversion_status",
    "metadata_sources",
)


# --- Serialization -------------------------------------------------------------------------


def _last_sent_subquery():  # type: ignore[no-untyped-def]
    return (
        select(SendLog.book_id, func.max(SendLog.sent_at).label("last_sent_at"))
        .where(SendLog.status == "sent")
        .group_by(SendLog.book_id)
        .subquery()
    )


def to_out(book: Book, last_sent_at=None, sends=None) -> BookOut:  # type: ignore[no-untyped-def]
    return BookOut(
        id=book.id,
        library_id=book.library_id,
        folder_id=book.folder_id,
        title=book.title,
        author=book.author,
        series=book.series,
        series_index=book.series_index,
        language=book.language,
        isbn=book.isbn,
        published_year=book.published_year,
        is_favorite=book.is_favorite,
        reading_progress=book.reading_progress,
        reading_cfi=book.reading_cfi,
        conversion_status=book.conversion_status,
        format=book.asset.original_format,
        has_cover=book.asset.cover_path is not None,
        cover_color=book.asset.cover_color,
        cover_version=book.asset.cover_version,
        created_at=book.created_at,
        updated_at=book.updated_at,
        deleted_at=book.deleted_at,
        last_sent_at=last_sent_at,
        epub_size_bytes=book.asset.epub_size_bytes if book.asset.epub_ready else None,
        sends=sends or [],
    )


def get(session: Session, book_id: int, *, include_deleted: bool = False) -> Book:
    book = session.get(Book, book_id)
    if book is None or (not include_deleted and book.deleted_at is not None):
        raise NotFound("Book not found")
    return book


def detail(session: Session, book_id: int) -> BookDetail:
    book = get(session, book_id)
    last_sent = session.scalar(
        select(func.max(SendLog.sent_at)).where(
            SendLog.book_id == book.id, SendLog.status == "sent"
        )
    )
    siblings = session.execute(
        select(Book.id, Library.id, Library.name, Library.slug)
        .join(Library, Library.id == Book.library_id)
        .where(Book.asset_id == book.asset_id, Book.id != book.id, Book.deleted_at.is_(None))
        .order_by(Library.name)
    ).all()
    base = to_out(book, last_sent, sending.badges(session, [book.id]).get(book.id))
    return BookDetail(
        **base.model_dump(),
        description=book.description,
        publisher=book.publisher,
        notes=book.notes,
        metadata_sources=read_sources(book.metadata_sources),
        enriched_at=book.enriched_at,
        asset=AssetOut.model_validate(book.asset).model_copy(
            update={"has_cover": book.asset.cover_path is not None}
        ),
        folder_path=[
            FolderOut.model_validate(f) for f in folder_service.path(session, book.folder_id)
        ],
        also_in=[
            LibraryRef(book_id=bid, library_id=lid, library_name=name, library_slug=slug)
            for bid, lid, name, slug in siblings
        ],
        source=clips.book_source(book.source_ref) or discover.book_source(session, book.source_ref),
    )


# --- Listing -------------------------------------------------------------------------------


@dataclass
class BookQuery:
    folder_id: int | None = None
    include_subfolders: bool = True
    q: str | None = None
    favorite: bool | None = None
    formats: list[str] | None = None
    languages: list[str] | None = None
    conversion_status: str | None = None
    sent: bool | None = None
    sort: SortField = SortField.created_at
    order: str = "desc"
    page: int = 1
    limit: int = 100


def list_books(session: Session, library_id: int, query: BookQuery) -> tuple[list[BookOut], int]:
    last_sent = _last_sent_subquery()
    stmt: Select = (
        select(Book, last_sent.c.last_sent_at)
        .join(BookAsset, BookAsset.id == Book.asset_id)
        .outerjoin(last_sent, last_sent.c.book_id == Book.id)
        .where(Book.library_id == library_id, Book.deleted_at.is_(None))
    )
    if query.folder_id is not None:
        folder_service.get_in_library(session, library_id, query.folder_id)
        ids = (
            folder_service.subtree_ids(session, query.folder_id)
            if query.include_subfolders
            else [query.folder_id]
        )
        stmt = stmt.where(Book.folder_id.in_(ids))
    if query.favorite is not None:
        stmt = stmt.where(Book.is_favorite.is_(query.favorite))
    if query.formats:
        stmt = stmt.where(BookAsset.original_format.in_([f.lower() for f in query.formats]))
    if query.languages:
        stmt = stmt.where(Book.language.in_(query.languages))
    if query.conversion_status:
        stmt = stmt.where(Book.conversion_status == query.conversion_status)
    if query.sent is not None:
        stmt = stmt.where(
            last_sent.c.last_sent_at.is_not(None)
            if query.sent
            else last_sent.c.last_sent_at.is_(None)
        )
    if query.q and (match := search.match_expression(query.q)):
        stmt = stmt.where(
            Book.id.in_(
                select(text("rowid"))
                .select_from(text("books_fts"))
                .where(text("books_fts MATCH :match").bindparams(match=match))
            )
        )

    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0

    desc = query.order == "desc"
    sort_col = {
        SortField.created_at: Book.created_at,
        SortField.title: Book.title.collate("PL"),
        SortField.author: Book.author.collate("PL"),
        SortField.published_year: Book.published_year,
        SortField.last_sent: last_sent.c.last_sent_at,
    }[query.sort]
    raw_col = {
        SortField.title: Book.title,
        SortField.author: Book.author,
    }.get(query.sort, sort_col)
    order = [raw_col.is_(None)]  # NULLs last in either direction
    order.append(sort_col.desc() if desc else sort_col.asc())
    if query.sort != SortField.title:
        order.append(Book.title.collate("PL").asc())
    order.append(Book.id.desc() if desc else Book.id.asc())

    stmt = stmt.order_by(*order).offset((query.page - 1) * query.limit).limit(query.limit)
    rows = session.execute(stmt).all()
    sends = sending.badges(session, [book.id for book, _ in rows])
    return [to_out(book, sent_at, sends.get(book.id)) for book, sent_at in rows], total


def list_trash(
    session: Session, library_id: int, *, page: int = 1, limit: int = 100
) -> tuple[list[BookOut], int]:
    """List soft-deleted books in a library, newest deletions first."""
    base = select(Book).where(Book.library_id == library_id, Book.deleted_at.is_not(None))
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        session.scalars(
            base.order_by(Book.deleted_at.desc(), Book.id.desc())
            .offset((page - 1) * limit)
            .limit(limit)
        )
    )
    return [to_out(book) for book in rows], total


# --- Upload --------------------------------------------------------------------------------


def _format_of(filename: str) -> str | None:
    if "." not in filename:
        return None
    ext = filename.rsplit(".", 1)[1].lower()
    return ext if ext in SUPPORTED_FORMATS else None


def ingest(
    session: Session,
    storage: Storage,
    library_id: int,
    filename: str,
    stream: BinaryIO,
    folder_id: int | None,
    max_bytes: int,
    worker: Worker | None = None,
    enrich: EnrichRequest | None = None,
) -> UploadResult:
    """Store one uploaded file and create its ``books`` row (dedupe by SHA-256).

    With ``worker``, a new asset's conversion (and, with ``enrich``, the book's metadata lookup)
    is queued in the same transaction.
    """
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1] or "untitled"
    if _format_of(filename) is None:
        return UploadResult(filename=filename, status="rejected", reason="Unsupported format")
    try:
        staged = storage.stage(stream, max_bytes)
    except TooLarge:
        return UploadResult(filename=filename, status="rejected", reason="File is too large")
    return ingest_staged(session, storage, library_id, filename, staged, folder_id, worker, enrich)


@dataclass
class Seed:
    """Metadata a catalogue already knows about a fetched file (Discover, SPEC §3.10)."""

    meta: Metadata
    source: str  # e.g. ``provider:gutenberg``
    source_ref: str | None = None  # e.g. ``gutenberg:1342``


def ingest_staged(
    session: Session,
    storage: Storage,
    library_id: int,
    filename: str,
    staged: StagedFile,
    folder_id: int | None,
    worker: Worker | None = None,
    enrich: EnrichRequest | None = None,
    seed: Seed | None = None,
) -> UploadResult:
    """Turn a staged file into a ``books`` row: the shared path of uploads and Discover fetches.

    The staged file is committed into storage or discarded; the caller must not reuse it.
    """
    fmt = _format_of(filename)
    if fmt is None:
        storage.discard(staged)
        return UploadResult(filename=filename, status="rejected", reason="Unsupported format")
    if staged.size == 0:
        storage.discard(staged)
        return UploadResult(filename=filename, status="rejected", reason="File is empty")

    try:
        return _ingest_staged(
            session, storage, library_id, filename, fmt, staged, folder_id, worker, enrich, seed
        )
    except IntegrityError:
        # A concurrent upload of the same file won the race; retry against its rows.
        session.rollback()
        return _ingest_staged(
            session, storage, library_id, filename, fmt, staged, folder_id, worker, enrich, seed
        )


def _ingest_staged(
    session: Session,
    storage: Storage,
    library_id: int,
    filename: str,
    fmt: str,
    staged: StagedFile,
    folder_id: int | None,
    worker: Worker | None,
    enrich: EnrichRequest | None = None,
    seed: Seed | None = None,
) -> UploadResult:
    new_asset = False
    asset = session.scalar(select(BookAsset).where(BookAsset.original_sha256 == staged.sha256))
    if asset is not None:
        storage.discard(staged)
        existing = session.scalar(
            select(Book).where(Book.library_id == library_id, Book.asset_id == asset.id)
        )
        if existing is not None:
            if existing.deleted_at is None:
                return UploadResult(
                    filename=filename,
                    status="skipped",
                    reason="Already in this library",
                    existing_book_id=existing.id,
                )
            # Re-uploading a file that is sitting in this library's trash restores it cleanly.
            existing.deleted_at = None
            existing.folder_id = folder_id
            existing.updated_at = utcnow()
            if seed is not None:
                apply_auto(existing, seed.meta, seed.source)
                if not existing.source_ref and seed.source_ref:
                    existing.source_ref = seed.source_ref
            session.flush()
            search.index_books(session, [existing.id])
            session.commit()
            return UploadResult(filename=filename, status="added", book=to_out(existing))
    else:
        storage.commit(staged, fmt)
        asset = BookAsset(
            original_sha256=staged.sha256,
            original_filename=filename,
            original_format=fmt,
            original_size_bytes=staged.size,
            epub_ready=False,
        )
        session.add(asset)
        session.flush()
        new_asset = True

    guess = parse_filename(filename)
    sources = {"title": "filename"}
    for name in ("author", "series", "series_index"):
        if getattr(guess, name) is not None:
            sources[name] = "filename"
    if guess.year:
        sources["published_year"] = "filename"
    book = Book(
        library_id=library_id,
        asset_id=asset.id,
        folder_id=folder_id,
        title=guess.title,
        author=guess.author,
        series=guess.series,
        series_index=guess.series_index,
        published_year=guess.year,
        metadata_sources=dump_sources(sources),
        conversion_status=conversion.asset_status(session, asset),
        source_ref=seed.source_ref if seed else None,
    )
    if seed is not None:
        # Catalogue metadata outranks a guess from the file name, never an operator's edit.
        apply_auto(book, seed.meta, seed.source)
    session.add(book)
    session.flush()
    if new_asset and worker is not None:
        conversion.enqueue(session, worker, asset, book_id=book.id)
        session.refresh(book)
    if enrich is not None and worker is not None:
        # Queued after the conversion, so it can read (and write back into) the new EPUB.
        enrichment.enqueue_enrich(session, worker, book, enrich)
    search.index_books(session, [book.id])
    session.commit()
    return UploadResult(filename=filename, status="added", book=to_out(book))


# --- Edit / copy / delete ------------------------------------------------------------------


def update_book(
    session: Session, book_id: int, data: BookUpdate, worker: Worker | None = None
) -> Book:
    """Edit a book. Edited metadata is marked as the operator's, and the EPUB follows it."""
    book = get(session, book_id)
    fields = data.model_dump(exclude_unset=True)
    if "folder_id" in fields:
        folder_service.get_in_library(session, book.library_id, fields["folder_id"])
    if "title" in fields and not (fields["title"] or "").strip():
        raise Invalid("Title must not be blank")
    changed: list[str] = []
    for key, value in fields.items():
        if isinstance(value, str):
            value = value.strip() or None
            if key == "title" and value is None:
                continue
        if getattr(book, key) != value:
            changed.append(key)
        setattr(book, key, value)
    mark_user(book, [k for k in changed if k in enrichment.EPUB_FIELDS])
    book.updated_at = utcnow()
    session.flush()
    search.index_books(session, [book.id])
    if worker is not None and any(k in enrichment.EPUB_FIELDS for k in changed):
        enrichment.enqueue_writeback(session, worker, book)
    session.commit()
    return book


def set_progress(
    session: Session, book_id: int, progress: float | None, cfi: str | None
) -> BookOut:
    """Save the reader's position (0..1 fraction and optional EPUB CFI). Never touches EPUB/FTS."""
    book = get(session, book_id)
    book.reading_progress = None if progress is None else max(0.0, min(1.0, float(progress)))
    book.reading_cfi = (cfi or "").strip() or None
    session.commit()
    last_sent = session.scalar(
        select(func.max(SendLog.sent_at)).where(
            SendLog.book_id == book.id, SendLog.status == "sent"
        )
    )
    return to_out(book, last_sent, sending.badges(session, [book.id]).get(book.id))


def copy_to_library(
    session: Session, book: Book, target_library_id: int, target_folder_id: int | None
) -> Book:
    """New ``books`` row in another library, sharing the same asset (no file copy)."""
    if session.get(Library, target_library_id) is None:
        raise NotFound("Target library not found")
    folder_service.get_in_library(session, target_library_id, target_folder_id)
    existing = session.scalar(
        select(Book).where(Book.library_id == target_library_id, Book.asset_id == book.asset_id)
    )
    if existing is not None:
        if existing.deleted_at is None:
            raise Conflict("Already in the target library")
        existing.deleted_at = None
        existing.folder_id = target_folder_id
        existing.updated_at = utcnow()
        session.flush()
        search.index_books(session, [existing.id])
        return existing
    clone = Book(
        library_id=target_library_id,
        asset_id=book.asset_id,
        folder_id=target_folder_id,
        **{f: getattr(book, f) for f in _COPY_FIELDS},
    )
    session.add(clone)
    session.flush()
    search.index_books(session, [clone.id])
    return clone


def soft_delete_books(
    session: Session, book_ids: Iterable[int], worker: Worker | None = None
) -> list[int]:
    """Move active ``books`` rows to trash. Assets and files stay intact for the recovery window."""
    books = list(
        session.scalars(select(Book).where(Book.id.in_(list(book_ids)), Book.deleted_at.is_(None)))
    )
    if not books:
        return []
    deleted = [b.id for b in books]
    asset_ids = {b.asset_id for b in books}
    now = utcnow()
    for b in books:
        b.deleted_at = now
        b.updated_at = now
    session.flush()
    search.unindex_books(session, deleted)
    job_service.cancel_for_books(session, worker, deleted)
    # Cancel asset-wide jobs (conversion) only if no active book still references the asset.
    inactive_assets = list(
        session.scalars(
            select(BookAsset.id).where(
                BookAsset.id.in_(asset_ids),
                ~select(Book.id)
                .where(Book.asset_id == BookAsset.id, Book.deleted_at.is_(None))
                .exists(),
            )
        )
    )
    job_service.cancel_for_assets(session, worker, inactive_assets)
    session.commit()
    return deleted


def restore_books(session: Session, book_ids: Iterable[int]) -> list[int]:
    """Recover soft-deleted books back into their library."""
    books = list(
        session.scalars(
            select(Book).where(Book.id.in_(list(book_ids)), Book.deleted_at.is_not(None))
        )
    )
    if not books:
        return []
    restored = [b.id for b in books]
    now = utcnow()
    for b in books:
        b.deleted_at = None
        b.updated_at = now
    session.flush()
    search.index_books(session, restored)
    session.commit()
    return restored


def purge_books(
    session: Session, storage: Storage, book_ids: Iterable[int], worker: Worker | None = None
) -> list[int]:
    """Permanently delete ``books`` rows, then remove any asset that no other row references."""
    books = list(session.scalars(select(Book).where(Book.id.in_(list(book_ids)))))
    if not books:
        return []
    deleted = [b.id for b in books]
    asset_ids = {b.asset_id for b in books}
    search.unindex_books(session, deleted)
    job_service.cancel_for_books(session, worker, deleted)
    for b in books:
        session.delete(b)
    session.flush()

    orphaned = list(
        session.scalars(
            select(BookAsset).where(
                BookAsset.id.in_(asset_ids),
                ~select(Book.id).where(Book.asset_id == BookAsset.id).exists(),
            )
        )
    )
    shas = [a.original_sha256 for a in orphaned]
    job_service.cancel_for_assets(session, worker, [a.id for a in orphaned])
    for asset in orphaned:
        session.delete(asset)
    session.commit()
    # Files go last, once the rows are gone; a crash here only leaves unreferenced files behind.
    for sha in shas:
        storage.remove_asset(sha)
    return deleted


def empty_trash(
    session: Session, storage: Storage, library_id: int, worker: Worker | None = None
) -> list[int]:
    """Permanently purge all trashed books in ``library_id``."""
    ids = list(
        session.scalars(
            select(Book.id).where(Book.library_id == library_id, Book.deleted_at.is_not(None))
        )
    )
    return purge_books(session, storage, ids, worker)


def purge_expired_trash(
    session: Session, storage: Storage, retention: timedelta, worker: Worker | None = None
) -> list[int]:
    """Permanently purge all trashed books older than ``retention`` across all libraries."""
    cutoff = utcnow() - retention
    ids = list(
        session.scalars(
            select(Book.id).where(Book.deleted_at.is_not(None), Book.deleted_at <= cutoff)
        )
    )
    return purge_books(session, storage, ids, worker)


# Keep delete_books as an alias for permanent removal (e.g. library deletion).
delete_books = purge_books


# --- Bulk ----------------------------------------------------------------------------------


def bulk(
    session: Session,
    storage: Storage,
    library_id: int,
    req: BulkRequest,
    worker: Worker | None = None,
    box: SecretBox | None = None,
) -> BulkResponse:
    ids = list(dict.fromkeys(req.book_ids))
    is_trash_action = req.action in (BulkAction.restore, BulkAction.purge)
    books = list(
        session.scalars(
            select(Book).where(
                Book.id.in_(ids),
                Book.library_id == library_id,
                Book.deleted_at.is_not(None) if is_trash_action else Book.deleted_at.is_(None),
            )
        )
    )
    found = {b.id for b in books}
    missing = [i for i in ids if i not in found]
    if missing:
        raise NotFound(f"Books not found in this library: {missing[:20]}")

    resp = BulkResponse(action=req.action, affected=[])
    match req.action:
        case BulkAction.send:
            if worker is None or box is None:
                raise NotImplementedYet("No background worker")
            # Problems that apply to every book (no SMTP, no Kindle) fail the whole request.
            sending.preflight_common(session, box, library_id, req.kindle_target_id)
            for b in books:
                try:
                    with session.begin_nested():
                        sending.enqueue_send(
                            session,
                            worker,
                            box,
                            b,
                            req.kindle_target_id,
                            compress_if_needed=req.compress_if_needed,
                        )
                except (Conflict, Invalid) as exc:
                    resp.skipped.append(BulkSkip(book_id=b.id, reason=exc.message))
                    continue
                resp.affected.append(b.id)
            session.commit()
        case BulkAction.convert:
            if worker is None:
                raise NotImplementedYet("No background worker")
            seen: set[int] = set()
            for b in books:
                if b.asset_id in seen:
                    continue
                seen.add(b.asset_id)
                try:
                    with session.begin_nested():
                        conversion.enqueue(session, worker, b.asset, book_id=b.id)
                except (Conflict, Invalid) as exc:
                    resp.skipped.append(BulkSkip(book_id=b.id, reason=exc.message))
                    continue
                resp.affected.append(b.id)
            session.commit()
        case BulkAction.enrich:
            if worker is None:
                raise NotImplementedYet("No background worker")
            for b in books:
                try:
                    with session.begin_nested():
                        enrichment.enqueue_enrich(
                            session, worker, b, EnrichRequest(auto_apply=True)
                        )
                except Conflict as exc:
                    resp.skipped.append(BulkSkip(book_id=b.id, reason=exc.message))
                    continue
                resp.affected.append(b.id)
            session.commit()
        case BulkAction.move:
            folder_service.get_in_library(session, library_id, req.folder_id)
            now = utcnow()
            for b in books:
                b.folder_id = req.folder_id
                b.updated_at = now
            resp.affected = [b.id for b in books]
            session.commit()
        case BulkAction.favorite | BulkAction.unfavorite:
            value = req.action == BulkAction.favorite
            now = utcnow()
            for b in books:
                if b.is_favorite != value:
                    b.is_favorite = value
                    b.updated_at = now
            resp.affected = [b.id for b in books]
            session.commit()
        case BulkAction.copy:
            if req.target_library_id is None:
                raise Invalid("target_library_id is required for copy")
            if req.target_library_id == library_id:
                raise Invalid("Books are already in this library")
            if session.get(Library, req.target_library_id) is None:
                raise NotFound("Target library not found")
            folder_service.get_in_library(session, req.target_library_id, req.target_folder_id)
            for b in books:
                try:
                    with session.begin_nested():
                        clone = copy_to_library(
                            session, b, req.target_library_id, req.target_folder_id
                        )
                except (Conflict, IntegrityError):
                    resp.skipped.append(BulkSkip(book_id=b.id, reason="Already in that library"))
                    continue
                resp.affected.append(b.id)
                resp.created.append(clone.id)
            session.commit()
        case BulkAction.delete:
            resp.affected = soft_delete_books(session, ids, worker)
        case BulkAction.restore:
            resp.affected = restore_books(session, ids)
        case BulkAction.purge:
            resp.affected = purge_books(session, storage, ids, worker)
    return resp
