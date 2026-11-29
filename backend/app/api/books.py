from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import SessionDep, SettingsDep, StorageDep
from app.schemas import (
    BookDetail,
    BookOut,
    BookPage,
    BookUpdate,
    BulkRequest,
    BulkResponse,
    CopyRequest,
    SortField,
    UploadResponse,
)
from app.services import books as service
from app.services import folders as folder_service
from app.services import libraries as library_service
from app.services.errors import NotFound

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
    files: Annotated[list[UploadFile], File(description="One or more ebook files")],
    folder_id: Annotated[int | None, Form()] = None,
) -> UploadResponse:
    library_service.get(session, library_id)
    folder_service.get_in_library(session, library_id, folder_id)
    results = [
        service.ingest(
            session,
            storage,
            library_id,
            f.filename or "untitled",
            f.file,
            folder_id,
            settings.max_upload_bytes,
        )
        for f in files
    ]
    return UploadResponse(results=results)


@router.post("/libraries/{library_id}/books/bulk", response_model=BulkResponse)
def bulk_action(
    library_id: int, req: BulkRequest, session: SessionDep, storage: StorageDep
) -> BulkResponse:
    library_service.get(session, library_id)
    return service.bulk(session, storage, library_id, req)


@router.get("/books/{book_id}", response_model=BookDetail)
def get_book(book_id: int, session: SessionDep) -> BookDetail:
    return service.detail(session, book_id)


@router.patch("/books/{book_id}", response_model=BookDetail)
def update_book(book_id: int, data: BookUpdate, session: SessionDep) -> BookDetail:
    service.update_book(session, book_id, data)
    return service.detail(session, book_id)


@router.delete("/books/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book(book_id: int, session: SessionDep, storage: StorageDep) -> Response:
    service.get(session, book_id)
    service.delete_books(session, storage, [book_id])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/books/{book_id}/copy", response_model=BookOut, status_code=status.HTTP_201_CREATED)
def copy_book(book_id: int, req: CopyRequest, session: SessionDep) -> BookOut:
    book = service.get(session, book_id)
    clone = service.copy_to_library(session, book, req.target_library_id, req.target_folder_id)
    session.commit()
    return service.to_out(clone)


@router.get("/books/{book_id}/files/original")
def download_original(book_id: int, session: SessionDep, storage: StorageDep) -> FileResponse:
    book = service.get(session, book_id)
    path = storage.original_path(book.asset.original_sha256, book.asset.original_format)
    if not path.exists():
        raise NotFound("Original file is missing on disk")
    return FileResponse(path, filename=book.asset.original_filename)
