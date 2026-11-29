"""Pydantic v2 request/response schemas for /api/v1."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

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
    cover_source: str | None = None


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
    # Dominant colour shown while the cover loads, and its cache key (``?v=`` on the cover URL).
    cover_color: str | None = None
    cover_version: str | None = None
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
    publisher: str | None = None
    notes: str | None
    # Where each metadata field came from: filename, ai, embedded, provider:<name>, applied:…, user.
    metadata_sources: dict[str, str] = {}
    enriched_at: datetime | None = None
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
    publisher: str | None = Field(default=None, max_length=512)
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
    convert = "convert"
    enrich = "enrich"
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


# --- Jobs ----------------------------------------------------------------------------------


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


ACTIVE_JOB_STATUSES = (JobStatus.queued, JobStatus.running)


class ConvertMode(StrEnum):
    auto = "auto"
    calibre = "calibre"
    ai_structured = "ai_structured"
    ai_agentic = "ai_agentic"


class ConvertRequest(BaseModel):
    mode: ConvertMode = ConvertMode.auto
    model: str | None = Field(default=None, max_length=200, description="Override the model name")
    time_limit_minutes: int | None = Field(default=None, ge=1, le=240)


class JobOut(BaseModel):
    id: int
    type: str
    status: JobStatus
    progress: float
    progress_message: str | None
    error_message: str | None
    payload: dict[str, object]
    asset_id: int | None
    book_id: int | None
    book_ids: list[int] = []
    title: str | None = None
    author: str | None = None
    format: str | None = None
    attempts: int
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobDetail(JobOut):
    log_text: str
    # What the job produced for the UI; for ``enrich``: query, candidates, provider outcomes.
    result: dict[str, Any] | None = None


class JobPage(BaseModel):
    items: list[JobOut]
    total: int
    active: int


# --- Metadata & covers -----------------------------------------------------------------


class EnrichRequest(BaseModel):
    """``query`` searches by free text (title, author or ISBN) instead of the book's fields."""

    query: str | None = Field(default=None, max_length=300)
    # Apply a confident match (uploads, bulk). Without an ISBN match only edition-independent
    # fields are applied.
    auto_apply: bool = False
    # Apply a record carrying the book's own ISBN (the single-book "Find metadata").
    apply_isbn_match: bool = False
    lookup: bool = True


class MetadataValues(BaseModel):
    title: str | None = Field(default=None, max_length=1024)
    author: str | None = Field(default=None, max_length=1024)
    series: str | None = Field(default=None, max_length=1024)
    series_index: float | None = None
    language: str | None = Field(default=None, max_length=16)
    isbn: str | None = Field(default=None, max_length=32)
    published_year: int | None = Field(default=None, ge=0, le=9999)
    publisher: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=20_000)


class EnrichApply(BaseModel):
    """Values the operator picked from a candidate. Only the fields sent are changed."""

    provider: str | None = Field(default=None, max_length=32)
    fields: MetadataValues = MetadataValues()
    cover_url: str | None = Field(default=None, max_length=2000)


class BookJobResponse(BaseModel):
    book: BookDetail
    job: JobDetail | None = None


# --- Settings ------------------------------------------------------------------------------


class AIProfileOut(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key_set: bool = False
    api_key_hint: str | None = None
    configured: bool = False


class AISettingsOut(BaseModel):
    text: AIProfileOut
    vision: AIProfileOut


class MetadataSettingsOut(BaseModel):
    providers: dict[str, bool]
    lookup_on_upload: bool = True
    ai_cleanup: bool = True


class SettingsOut(BaseModel):
    ai: AISettingsOut
    metadata: MetadataSettingsOut


class AIProfilePatch(BaseModel):
    """Omit a field to keep it; send ``null`` or ``""`` to clear it."""

    base_url: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, max_length=200)
    api_key: str | None = Field(default=None, max_length=1000)

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip().rstrip("/")
        if not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v


class AISettingsPatch(BaseModel):
    text: AIProfilePatch | None = None
    vision: AIProfilePatch | None = None


class MetadataSettingsPatch(BaseModel):
    providers: dict[str, bool] | None = None
    lookup_on_upload: bool | None = None
    ai_cleanup: bool | None = None


class SettingsPatch(BaseModel):
    ai: AISettingsPatch | None = None
    metadata: MetadataSettingsPatch | None = None
