from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import SecretBoxDep, SessionDep, SettingsDep, StorageDep, WorkerDep
from app.schemas import (
    BookDetail,
    BookJobResponse,
    BookOut,
    BookPage,
    BookUpdate,
    BulkRequest,
    BulkResponse,
    ConvertRequest,
    CopyRequest,
    EmptyTrashResponse,
    EnrichApply,
    EnrichRequest,
    JobDetail,
    ReadingProgressUpdate,
    SortField,
    TrashPage,
    UploadResponse,
)
from app.services import books as service
from app.services import conversion, covers, enrichment
from app.services import folders as folder_service
from app.services import jobs as job_service
from app.services import libraries as library_service
from app.services import settings as settings_service
from app.services.errors import Invalid, NotFound

router = APIRouter(tags=["books"])


@router.get("/libraries/{library_id}/books", response_model=BookPage)
def list_books(
    library_id: int,
    session: SessionDep,
    folder_id: int | None = None,
    include_subfolders: bool = True,
    q: Annotated[str | None, Query(max_length=500)] = None,
    favorite: bool | None = None,
    format: Annotated[list[str] | None, Query()] = None,
    language: Annotated[list[str] | None, Query()] = None,
    conversion_status: str | None = None,
    sent: bool | None = None,
    sort: SortField = SortField.created_at,
    order: Literal["asc", "desc"] = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> BookPage:
    library_service.get(session, library_id)
    query = service.BookQuery(
        folder_id=folder_id,
        include_subfolders=include_subfolders,
        q=q,
        favorite=favorite,
        formats=format,
        languages=language,
        conversion_status=conversion_status,
        sent=sent,
        sort=sort,
        order=order,
        page=page,
        limit=limit,
    )
    items, total = service.list_books(session, library_id, query)
    return BookPage(items=items, total=total, page=page, limit=limit)


@router.post("/libraries/{library_id}/books/upload", response_model=UploadResponse)
def upload_books(
    library_id: int,
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    worker: WorkerDep,
    files: Annotated[list[UploadFile], File(description="One or more ebook files")],
    folder_id: Annotated[int | None, Form()] = None,
) -> UploadResponse:
    library_service.get(session, library_id)
    folder_service.get_in_library(session, library_id, folder_id)
    enrich = None
    if settings.enrich_on_upload:
        prefs = settings_service.metadata_settings(session)
        enrich = EnrichRequest(lookup=prefs.lookup_on_upload, auto_apply=True)
    results = [
        service.ingest(
            session,
            storage,
            library_id,
            f.filename or "untitled",
            f.file,
            folder_id,
            settings.max_upload_bytes,
            worker,
            enrich,
        )
        for f in files
    ]
    worker.wake()  # conversions run in the background worker, never here
    return UploadResponse(results=results)


@router.post("/libraries/{library_id}/books/bulk", response_model=BulkResponse)
def bulk_action(
    library_id: int,
    req: BulkRequest,
    session: SessionDep,
    storage: StorageDep,
    worker: WorkerDep,
    box: SecretBoxDep,
) -> BulkResponse:
    library_service.get(session, library_id)
    resp = service.bulk(session, storage, library_id, req, worker, box)
    worker.wake()
    return resp


@router.get("/books/{book_id}", response_model=BookDetail)
def get_book(book_id: int, session: SessionDep) -> BookDetail:
    return service.detail(session, book_id)


@router.patch("/books/{book_id}", response_model=BookDetail)
def update_book(
    book_id: int, data: BookUpdate, session: SessionDep, worker: WorkerDep
) -> BookDetail:
    service.update_book(session, book_id, data, worker)
    worker.wake()  # the EPUB write-back runs in the background
    return service.detail(session, book_id)


@router.put("/books/{book_id}/progress", response_model=BookOut)
def update_progress(book_id: int, data: ReadingProgressUpdate, session: SessionDep) -> BookOut:
    return service.set_progress(session, book_id, data.progress, data.cfi)


@router.delete("/books/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book(
    book_id: int,
    session: SessionDep,
    storage: StorageDep,
    worker: WorkerDep,
    permanent: bool = False,
) -> Response:
    if permanent:
        service.get(session, book_id, include_deleted=True)
        service.purge_books(session, storage, [book_id], worker)
    else:
        service.get(session, book_id)
        service.soft_delete_books(session, [book_id], worker)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/libraries/{library_id}/trash", response_model=TrashPage)
def list_trash(
    library_id: int,
    session: SessionDep,
    settings: SettingsDep,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> TrashPage:
    library_service.get(session, library_id)
    items, total = service.list_trash(session, library_id, page=page, limit=limit)
    return TrashPage(
        items=items,
        total=total,
        page=page,
        limit=limit,
        retention_days=settings.trash_retention_days,
    )


@router.post("/books/{book_id}/restore", response_model=BookOut)
def restore_book(book_id: int, session: SessionDep) -> BookOut:
    book = service.get(session, book_id, include_deleted=True)
    if book.deleted_at is None:
        raise Invalid("Book is not in trash")
    service.restore_books(session, [book_id])
    session.refresh(book)
    return service.to_out(book)


@router.post("/libraries/{library_id}/trash/empty", response_model=EmptyTrashResponse)
def empty_trash(
    library_id: int, session: SessionDep, storage: StorageDep, worker: WorkerDep
) -> EmptyTrashResponse:
    library_service.get(session, library_id)
    purged = service.empty_trash(session, storage, library_id, worker)
    return EmptyTrashResponse(purged=len(purged))


@router.post("/books/{book_id}/copy", response_model=BookOut, status_code=status.HTTP_201_CREATED)
def copy_book(book_id: int, req: CopyRequest, session: SessionDep) -> BookOut:
    book = service.get(session, book_id)
    clone = service.copy_to_library(session, book, req.target_library_id, req.target_folder_id)
    session.commit()
    return service.to_out(clone)


@router.get("/books/{book_id}/files/original")
def download_original(
    book_id: int, session: SessionDep, storage: StorageDep, inline: bool = False
) -> FileResponse:
    """``?inline=true`` lets the browser show it (the reader's side-by-side PDF)."""
    book = service.get(session, book_id)
    path = storage.original_path(book.asset.original_sha256, book.asset.original_format)
    if not path.exists():
        raise NotFound("Original file is missing on disk")
    return FileResponse(
        path,
        filename=book.asset.original_filename,
        content_disposition_type="inline" if inline else "attachment",
    )


@router.post(
    "/books/{book_id}/convert", response_model=JobDetail, status_code=status.HTTP_202_ACCEPTED
)
def convert_book(
    book_id: int, req: ConvertRequest, session: SessionDep, worker: WorkerDep
) -> JobDetail:
    """Queue a (re)conversion from the original; the current EPUB stays until it is replaced."""
    book = service.get(session, book_id)
    job = conversion.enqueue(session, worker, book.asset, book_id=book.id, request=req)
    session.commit()
    worker.wake()
    return job_service.detail(session, job.id)


@router.get("/books/{book_id}/files/epub")
def download_epub(
    book_id: int, request: Request, session: SessionDep, storage: StorageDep
) -> Response:
    """Answers ``If-None-Match`` with 304, so the app can check a copy it saved for offline
    reading without downloading the book again."""
    book = service.get(session, book_id)
    path = storage.asset_dir(book.asset.original_sha256) / conversion.EPUB_NAME
    if not book.asset.epub_ready or not path.exists():
        raise NotFound("No EPUB yet; it is created by conversion")
    name = book.asset.original_filename.rsplit(".", 1)[0] + ".epub"
    response = FileResponse(
        path, filename=name, media_type="application/epub+zip", stat_result=path.stat()
    )
    etag = response.headers["etag"]
    if etag in {t.strip() for t in request.headers.get("if-none-match", "").split(",")}:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return response


# --- Metadata & covers -------------------------------------------------------------------------


def _with_job(session: SessionDep, book_id: int, job_id: int | None) -> BookJobResponse:
    return BookJobResponse(
        book=service.detail(session, book_id),
        job=job_service.detail(session, job_id) if job_id is not None else None,
    )


@router.post(
    "/books/{book_id}/enrich", response_model=JobDetail, status_code=status.HTTP_202_ACCEPTED
)
def enrich_book(
    book_id: int, session: SessionDep, worker: WorkerDep, req: EnrichRequest | None = None
) -> JobDetail:
    """Queue a lookup; candidates arrive in the job's ``result``. Never fetches here."""
    book = service.get(session, book_id)
    job = enrichment.enqueue_enrich(session, worker, book, req or EnrichRequest())
    session.commit()
    worker.wake()
    return job_service.detail(session, job.id)


@router.post("/books/{book_id}/enrich/apply", response_model=BookJobResponse)
def apply_enrichment(
    book_id: int, req: EnrichApply, session: SessionDep, worker: WorkerDep
) -> BookJobResponse:
    """Apply the chosen values now; the cover download and EPUB write-back run as a job."""
    book = service.get(session, book_id)
    job = enrichment.apply_candidate(session, worker, book, req)
    session.commit()
    worker.wake()
    return _with_job(session, book_id, job.id if job else None)


MAX_COVER_UPLOAD = 15 * 1024 * 1024


@router.put("/books/{book_id}/cover", response_model=BookJobResponse)
async def put_cover(
    book_id: int,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    worker: WorkerDep,
) -> BookJobResponse:
    """Either a multipart ``file`` (normalized right away) or ``{"url": …}`` / a ``url`` form
    field (downloaded by a ``cover`` job)."""
    book = service.get(session, book_id)
    kind = request.headers.get("content-type", "")
    url: str | None = None
    data: bytes | None = None
    if kind.startswith("application/json"):
        body = await request.json()
        url = body.get("url") if isinstance(body, dict) else None
    else:
        form = await request.form(max_part_size=MAX_COVER_UPLOAD)
        upload = form.get("file")
        if isinstance(upload, str) or upload is None:
            url = form.get("url") if isinstance(form.get("url"), str) else None  # type: ignore[assignment]
        else:
            data = await upload.read(MAX_COVER_UPLOAD + 1)
            if len(data) > MAX_COVER_UPLOAD:
                raise Invalid("The image is larger than 15 MB")
    if data is not None:
        try:
            normalized = covers.normalize(data)
        except covers.CoverError as exc:
            raise Invalid(str(exc)) from exc
        covers.install(storage, book.asset, normalized, "upload")
        job = enrichment.enqueue_writeback(session, worker, book)
    elif url:
        job = enrichment.enqueue_cover_url(session, worker, book, url)
    else:
        raise Invalid("Send an image file or a link to one")
    session.commit()
    worker.wake()
    return _with_job(session, book_id, job.id if job else None)


@router.get("/books/{book_id}/files/cover")
def get_cover(
    book_id: int, session: SessionDep, storage: StorageDep, v: str | None = None
) -> Response:
    book = service.get(session, book_id, include_deleted=True)
    asset = book.asset
    path = storage.asset_dir(asset.original_sha256) / covers.COVER_NAME
    if not asset.cover_path or not path.exists():
        raise NotFound("This book has no cover yet")
    # Versioned URLs (``?v=<cover_version>``) never change content: cache them for a year.
    immutable = v is not None and v == asset.cover_version
    cache = "public, max-age=31536000, immutable" if immutable else "no-cache"
    return FileResponse(
        path,
        media_type="image/webp",
        headers={"Cache-Control": cache, "ETag": f'"{asset.cover_version or ""}"'},
    )
