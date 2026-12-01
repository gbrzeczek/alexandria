"""Pydantic v2 request/response schemas for /api/v1."""

import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Libraries -----------------------------------------------------------------------------


class LibraryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class LibraryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    default_kindle_target_id: int | None = None


class LibraryOut(ORM):
    id: int
    name: str
    slug: str
    default_kindle_target_id: int | None
    created_at: datetime
    book_count: int = 0
    trash_count: int = 0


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


class SendBadge(BaseModel):
    """The latest delivery attempt of a book to one Kindle."""

    kindle_target_id: int | None
    target_name: str | None
    status: str
    sent_at: datetime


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
    reading_progress: float | None = None
    reading_cfi: str | None = None
    conversion_status: str
    format: str
    has_cover: bool
    # Dominant colour shown while the cover loads, and its cache key (``?v=`` on the cover URL).
    cover_color: str | None = None
    cover_version: str | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    last_sent_at: datetime | None = None
    # Size of ``book.epub`` (what Send to Kindle mails before any shrinking).
    epub_size_bytes: int | None = None
    # Latest attempt per Kindle, newest first.
    sends: list[SendBadge] = []


class LibraryRef(BaseModel):
    library_id: int
    library_name: str
    library_slug: str
    book_id: int


class BookSource(BaseModel):
    ref: str  # e.g. ``gutenberg:1342``
    label: str
    url: str | None = None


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
    # Where Discover fetched the file from (SPEC §3.10); null for uploads.
    source: BookSource | None = None


class BookPage(BaseModel):
    items: list[BookOut]
    total: int
    page: int
    limit: int


class TrashPage(BookPage):
    retention_days: int


class EmptyTrashResponse(BaseModel):
    purged: int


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
    reading_progress: float | None = Field(default=None, ge=0.0, le=1.0)
    reading_cfi: str | None = Field(default=None, max_length=512)
    folder_id: int | None = None


class ReadingProgressUpdate(BaseModel):
    progress: float | None = Field(default=None, ge=0.0, le=1.0)
    cfi: str | None = Field(default=None, max_length=512)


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
    restore = "restore"
    purge = "purge"


class BulkRequest(BaseModel):
    book_ids: list[int] = Field(min_length=1, max_length=10_000)
    action: BulkAction
    folder_id: int | None = None
    target_library_id: int | None = None
    target_folder_id: int | None = None
    kindle_target_id: int | None = None
    compress_if_needed: bool = False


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


# --- Kindle & delivery --------------------------------------------------------------------

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email(value: str) -> str:
    value = value.strip()
    if not _EMAIL.match(value):
        raise ValueError("Enter an email address such as name@kindle.com")
    return value


class KindleTargetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: str) -> str:
        return _email(v)


class KindleTargetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, min_length=3, max_length=320)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: str | None) -> str | None:
        return None if v is None else _email(v)


class SendLogOut(BaseModel):
    id: int
    book_id: int
    book_title: str
    library_id: int
    kindle_target_id: int | None
    # The target's current name, or ``None`` once it was removed (``recipient`` stays).
    target_name: str | None
    recipient: str | None
    sent_at: datetime
    file_size_bytes: int | None
    status: str
    error_message: str | None
    compressed: bool = False
    job_id: int | None = None


class SendLogPage(BaseModel):
    items: list[SendLogOut]
    total: int


class LibraryBrief(BaseModel):
    id: int
    name: str
    slug: str


class KindleTargetOut(BaseModel):
    id: int
    name: str
    email: str
    created_at: datetime
    # Libraries using this target as their default.
    default_for: list[LibraryBrief] = []
    last_send: SendLogOut | None = None


class SendRequest(BaseModel):
    """``kindle_target_id`` falls back to the library's default Kindle."""

    kindle_target_id: int | None = None
    # Shrink images when the EPUB is over the size limit (the stored EPUB is untouched).
    compress_if_needed: bool = False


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


SMTPSecurity = Literal["starttls", "ssl", "none"]


class SMTPSettingsOut(BaseModel):
    host: str | None = None
    port: int | None = None
    security: SMTPSecurity = "starttls"
    username: str | None = None
    from_email: str | None = None
    password_set: bool = False
    password_hint: str | None = None
    configured: bool = False


class KindleSettingsOut(BaseModel):
    # Largest EPUB mailed as is (MB = 2^20 bytes); base64 makes the message about a third larger.
    size_limit_mb: float = 20.0


class ClipsSettingsOut(BaseModel):
    """Web clips (SPEC §3.11): where shared links go, and how the article is chosen."""

    # Destination for links shared to the app (the Add books dialog picks its own).
    library_id: int | None = None
    folder_id: int | None = None
    # Let the Text AI profile choose the article's blocks (readability without one).
    ai_select: bool = True
    # The share page clips at once instead of waiting for "Clip".
    auto_submit: bool = True


class SettingsOut(BaseModel):
    ai: AISettingsOut
    metadata: MetadataSettingsOut
    smtp: SMTPSettingsOut = SMTPSettingsOut()
    kindle: KindleSettingsOut = KindleSettingsOut()
    clips: ClipsSettingsOut = ClipsSettingsOut()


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


class SMTPSettingsPatch(BaseModel):
    """Omit a field to keep it; send ``null`` or ``""`` to clear it."""

    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    security: SMTPSecurity | None = None
    username: str | None = Field(default=None, max_length=320)
    password: str | None = Field(default=None, max_length=1000)
    from_email: str | None = Field(default=None, max_length=320)

    @field_validator("from_email")
    @classmethod
    def _from(cls, v: str | None) -> str | None:
        return _email(v) if v and v.strip() else None

    @field_validator("host")
    @classmethod
    def _host(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        if v and ("://" in v or " " in v or "/" in v):
            raise ValueError("Enter just the server name, such as smtp.gmail.com")
        return v or None


class KindleSettingsPatch(BaseModel):
    size_limit_mb: float | None = Field(default=None, ge=1, le=200)


class ClipsSettingsPatch(BaseModel):
    """Omit a field to keep it; ``library_id``/``folder_id`` ``null`` clears it."""

    library_id: int | None = None
    folder_id: int | None = None
    ai_select: bool | None = None
    auto_submit: bool | None = None


class SettingsPatch(BaseModel):
    ai: AISettingsPatch | None = None
    metadata: MetadataSettingsPatch | None = None
    smtp: SMTPSettingsPatch | None = None
    kindle: KindleSettingsPatch | None = None
    clips: ClipsSettingsPatch | None = None


class ConnectionTestOut(BaseModel):
    ok: bool
    message: str
    latency_ms: int | None = None
    model: str | None = None


class SMTPTestRequest(SMTPSettingsPatch):
    """Optional unsaved overrides to test before saving; omitted fields use stored SMTP config."""


class AITestRequest(AIProfilePatch):
    """Test a text or vision AI profile; omitted fields use the stored profile."""

    kind: Literal["text", "vision"]


# --- Auth & health -------------------------------------------------------------------------


AuthMode = Literal["password", "none"]


class AuthStatusOut(BaseModel):
    mode: AuthMode
    enabled: bool
    setup_required: bool
    authenticated: bool
    locked_by_env: bool = False
    password_set: bool = False


class AuthSetupRequest(BaseModel):
    mode: AuthMode
    password: str | None = Field(default=None, max_length=1000)


class AuthLoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1000)


class AuthSettingsUpdate(BaseModel):
    mode: AuthMode | None = None
    current_password: str | None = Field(default=None, max_length=1000)
    new_password: str | None = Field(default=None, max_length=1000)


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    checks: dict[str, str]


# --- Discover (SPEC §3.10) ------------------------------------------------------------------


class DiscoverSourceOut(BaseModel):
    name: str
    label: str
    kind: str
    enabled: bool
    synced_at: datetime | None
    entry_count: int
    last_error: str | None
    # Gutenberg only: the download mirror (null = www.gutenberg.org).
    mirror_url: str | None = None
    # OPDS only: the catalogue's address.
    url: str | None = None
    syncing: bool = False
    # The last sync stopped at its page limit: only part of the catalogue is searchable.
    partial: bool = False
    # OPDS catalogues can be removed; the built-in sources only turned off.
    removable: bool = False


class DiscoverSourceCreate(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    label: str | None = Field(default=None, max_length=200)


class DiscoverSourcePatch(BaseModel):
    enabled: bool | None = None
    # Gutenberg only; null or "" goes back to the main site.
    mirror_url: str | None = Field(default=None, max_length=500)


class DiscoverResult(BaseModel):
    id: int
    source: str
    source_label: str
    source_id: str
    title: str
    author: str | None
    author_death_year: int | None
    language: str | None
    year: int | None
    subjects: str | None
    license: str | None
    cover_url: str | None
    cover_color: str | None
    formats: list[str]
    url: str | None
    # Public domain by US rules only: may still be protected in the EU (life + 70 years).
    eu_note: bool = False
    in_library_book_id: int | None = None


class DiscoverPage(BaseModel):
    items: list[DiscoverResult]
    total: int
    # Enabled sources whose catalogue has not been downloaded yet (results may be missing).
    pending_sources: list[str] = []


class DiscoverFetchRequest(BaseModel):
    library_id: int
    entry_id: int
    folder_id: int | None = None
    format: str | None = Field(default=None, max_length=16)


# --- Web clips (SPEC §3.11) ----------------------------------------------------------------


class ClipRequest(BaseModel):
    url: str = Field(max_length=4096)
    # Omitted (a shared link): the Web clips setting, else the first library.
    library_id: int | None = None
    folder_id: int | None = None
    # Clip again even though the library already holds this article.
    again: bool = False


class ClipResponse(BaseModel):
    # ``queued``: a new clip job; ``exists``: the library already holds it (``book_id``);
    # ``in_progress``: the same link is already being clipped into this library (``job``).
    status: Literal["queued", "exists", "in_progress"]
    job: JobDetail | None = None
    book_id: int | None = None
    # Where the clip goes (useful when the request named no library).
    library_id: int
    folder_id: int | None = None
