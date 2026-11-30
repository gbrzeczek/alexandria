"""SQLAlchemy ORM models. Schema changes go through Alembic migrations only."""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores naive UTC in SQLite and always returns timezone-aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    pass


class KindleTarget(Base):
    __tablename__ = "kindle_targets"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Library(Base):
    __tablename__ = "libraries"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(200), unique=True)
    default_kindle_target_id: Mapped[int | None] = mapped_column(
        ForeignKey("kindle_targets.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Folder(Base):
    __tablename__ = "folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(
        ForeignKey("libraries.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("folders.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class BookAsset(Base):
    __tablename__ = "book_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    original_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    original_filename: Mapped[str] = mapped_column(String(1024))
    original_format: Mapped[str] = mapped_column(String(16))
    original_size_bytes: Mapped[int] = mapped_column(BigInteger)
    epub_ready: Mapped[bool] = mapped_column(Boolean, default=False)
    epub_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    cover_path: Mapped[str | None] = mapped_column(String(1024))
    # Dominant colour (``#rrggbb``) for the loading placeholder, a short content hash used to
    # bust caches, and where the cover came from (ranks in ``services.covers.SOURCE_RANK``).
    cover_color: Mapped[str | None] = mapped_column(String(7))
    cover_version: Mapped[str | None] = mapped_column(String(16))
    cover_source: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Book(Base):
    __tablename__ = "books"
    __table_args__ = (UniqueConstraint("library_id", "asset_id", name="uq_books_library_asset"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(
        ForeignKey("libraries.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("book_assets.id", ondelete="RESTRICT"), index=True
    )
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(1024))
    author: Mapped[str | None] = mapped_column(String(1024))
    series: Mapped[str | None] = mapped_column(String(1024))
    series_index: Mapped[float | None] = mapped_column(Float)
    language: Mapped[str | None] = mapped_column(String(16))
    isbn: Mapped[str | None] = mapped_column(String(32))
    published_year: Mapped[int | None] = mapped_column(Integer)
    publisher: Mapped[str | None] = mapped_column(String(512))
    description: Mapped[str | None] = mapped_column(Text)
    # JSON object {field: source}; sources rank in ``services.metadata.fields.SOURCE_RANK``.
    # Automatic enrichment never overwrites a field whose source ranks higher than its own.
    metadata_sources: Mapped[str] = mapped_column(Text, default="{}")
    enriched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    notes: Mapped[str | None] = mapped_column(Text)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    reading_progress: Mapped[float | None] = mapped_column(Float)
    reading_cfi: Mapped[str | None] = mapped_column(String(512))
    conversion_status: Mapped[str] = mapped_column(String(32), default="pending")
    # Where the file came from when Discover fetched it (``gutenberg:1342``); null for uploads.
    source_ref: Mapped[str | None] = mapped_column(String(200), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    asset: Mapped[BookAsset] = relationship(lazy="joined")


class SendLog(Base):
    __tablename__ = "send_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    kindle_target_id: Mapped[int | None] = mapped_column(
        ForeignKey("kindle_targets.id", ondelete="SET NULL"), index=True
    )
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # ``sent`` or ``failed`` (SPEC §3.7).
    status: Mapped[str] = mapped_column(String(32))
    error_message: Mapped[str | None] = mapped_column(Text)
    # The address it went to, kept when the target is renamed or removed later.
    recipient: Mapped[str | None] = mapped_column(String(320))
    # True when images were shrunk to fit under the size limit.
    compressed: Mapped[bool] = mapped_column(Boolean, default=False)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))


class Job(Base):
    """A unit of background work (SPEC §3.3). Executed by ``app.services.worker`` only."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(32))
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("book_assets.id", ondelete="SET NULL"), index=True
    )
    book_id: Mapped[int | None] = mapped_column(ForeignKey("books.id", ondelete="SET NULL"))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    progress_message: Mapped[str | None] = mapped_column(String(500))
    log_text: Mapped[str] = mapped_column(Text, default="")
    error_message: Mapped[str | None] = mapped_column(Text)
    # What the job produced for the UI (e.g. metadata candidates); JSON, nullable.
    result_json: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Setting(Base):
    """Key/value settings. Secret values are Fernet tokens (see ``app.core.crypto``)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text)
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class MetadataCache(Base):
    """Cached responses of external metadata providers (AGENTS.md invariant 8)."""

    __tablename__ = "metadata_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 of provider + URL
    provider: Mapped[str] = mapped_column(String(32), index=True)
    url: Mapped[str] = mapped_column(Text)
    status_code: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)


class DiscoverSource(Base):
    """An open catalogue Discover searches (SPEC §3.10). Built-ins are seeded by the migration."""

    __tablename__ = "discover_sources"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Per-source options, e.g. ``{"mirror_url": "https://…"}`` for Gutenberg.
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Validator of the last catalogue download (ETag or Last-Modified), to skip unchanged ones.
    etag: Mapped[str | None] = mapped_column(String(200))
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    # The last sync stopped at its page limit, so only part of the catalogue is searchable.
    partial: Mapped[bool] = mapped_column(Boolean, default=False)


class DiscoverEntry(Base):
    """One book in a source's catalogue (metadata only; files are fetched on demand)."""

    __tablename__ = "discover_entries"
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_discover_source_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(
        ForeignKey("discover_sources.name", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(1024))
    author: Mapped[str | None] = mapped_column(String(1024))
    author_death_year: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str | None] = mapped_column(String(16), index=True)
    year: Mapped[int | None] = mapped_column(Integer)
    isbn: Mapped[str | None] = mapped_column(String(32))
    subjects: Mapped[str | None] = mapped_column(Text)
    license: Mapped[str | None] = mapped_column(String(200))
    cover_url: Mapped[str | None] = mapped_column(String(1024))
    cover_color: Mapped[str | None] = mapped_column(String(7))
    # A full-size cover for the book itself, when the catalogue has one besides the thumbnail.
    image_url: Mapped[str | None] = mapped_column(String(1024))
    # ``{"epub": url, …}`` when the catalogue lists files up front; else resolved at fetch time.
    formats_json: Mapped[str] = mapped_column(Text, default="{}")
    detail_url: Mapped[str | None] = mapped_column(String(1024))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
