"""Pydantic v2 request/response schemas for /api/v1."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Libraries -----------------------------------------------------------------------------


class LibraryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    inbox_path: str | None = None

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class LibraryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    inbox_path: str | None = None
    default_kindle_target_id: int | None = None


class LibraryOut(ORM):
    id: int
    name: str
    slug: str
    default_kindle_target_id: int | None
    inbox_path: str | None
    created_at: datetime
    book_count: int = 0


# --- Folders -------------------------------------------------------------------------------


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: int | None = None


class FolderUpdate(BaseModel):
    """``parent_id`` moves the folder; send ``null`` explicitly to move it to the root."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_id: int | None = None


class FolderOut(ORM):
    id: int
    library_id: int
    parent_id: int | None
    name: str
    created_at: datetime
    book_count: int = 0


# --- Books ---------------------------------------------------------------------------------


class SortField(StrEnum):
    created_at = "created_at"
    title = "title"
    author = "author"
    published_year = "published_year"
    last_sent = "last_sent"


class AssetOut(ORM):
    id: int
    original_sha256: str
    original_filename: str
    original_format: str
    original_size_bytes: int
    epub_ready: bool
    epub_size_bytes: int | None
    has_cover: bool = False


class BookOut(ORM):
    id: int
    library_id: int
    folder_id: int | None
    title: str
    author: str | None
    series: str | None
    series_index: float | None
    language: str | None
    isbn: str | None
    published_year: int | None
    is_favorite: bool
    conversion_status: str
    format: str
    has_cover: bool
    created_at: datetime
    updated_at: datetime
    last_sent_at: datetime | None = None


class LibraryRef(BaseModel):
    library_id: int
    library_name: str
    library_slug: str
    book_id: int


class BookDetail(BookOut):
    description: str | None
    notes: str | None
    asset: AssetOut
    folder_path: list[FolderOut] = []
    also_in: list[LibraryRef] = []


class BookPage(BaseModel):
    items: list[BookOut]
    total: int
    page: int
    limit: int


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=1024)
    author: str | None = None
    series: str | None = None
    series_index: float | None = None
    language: str | None = Field(default=None, max_length=16)
    isbn: str | None = Field(default=None, max_length=32)
    published_year: int | None = Field(default=None, ge=0, le=9999)
    description: str | None = None
    notes: str | None = None
    is_favorite: bool | None = None
    folder_id: int | None = None


class UploadResult(BaseModel):
    filename: str
    status: Literal["added", "skipped", "rejected"]
    reason: str | None = None
    book: BookOut | None = None
    existing_book_id: int | None = None


class UploadResponse(BaseModel):
    results: list[UploadResult]


class CopyRequest(BaseModel):
    target_library_id: int
    target_folder_id: int | None = None


class BulkAction(StrEnum):
    move = "move"
    copy = "copy"
    favorite = "favorite"
    unfavorite = "unfavorite"
    send = "send"
    delete = "delete"


class BulkRequest(BaseModel):
    book_ids: list[int] = Field(min_length=1, max_length=10_000)
    action: BulkAction
    folder_id: int | None = None
    target_library_id: int | None = None
    target_folder_id: int | None = None
    kindle_target_id: int | None = None


class BulkSkip(BaseModel):
    book_id: int
    reason: str


class BulkResponse(BaseModel):
    action: BulkAction
    affected: list[int]
    created: list[int] = []
    skipped: list[BulkSkip] = []
