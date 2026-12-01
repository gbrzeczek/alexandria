"""Runtime configuration, read from ``ALEXANDRIA_*`` environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SUPPORTED_FORMATS: tuple[str, ...] = ("epub", "mobi", "azw3", "pdf", "fb2", "docx", "rtf", "txt")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALEXANDRIA_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    database_url: str | None = None
    static_dir: Path | None = None
    max_upload_bytes: int = 512 * 1024 * 1024
    # Fernet key for secrets at rest; auto-generated into <data>/.secret_key when unset.
    secret_key: str | None = None

    # Background worker (SPEC §3.3). 0 disables the background threads (tests drain manually).
    worker_concurrency: int = 1
    worker_poll_seconds: float = 1.0
    job_max_attempts: int = 3
    trash_retention_days: int = 14

    # Conversion
    calibre_bin: str = "ebook-convert"
    calibre_timeout_seconds: int = 900
    ai_request_timeout_seconds: float = 180.0
    ai_max_tokens_per_job: int = 2_000_000
    ai_text_chunk_chars: int = 12_000
    ai_vision_batch_pages: int = 4
    agentic_max_iterations: int = 6
    agentic_run_timeout_seconds: int = 300
    agentic_default_time_limit_minutes: int = 20

    # Discover (SPEC §3.10): downloads and catalogue syncs run in their own worker lane.
    # 0 disables its threads (tests drain it manually) and the periodic catalogue refresh.
    fetch_concurrency: int = 1
    discover_sync_interval_days: int = 7

    # Web clips (SPEC §3.11): limits on what one clip downloads.
    clip_max_page_mb: int = 10
    clip_max_images: int = 60
    clip_max_image_total_mb: int = 40
    # AI selection (7b): one call plus one retry per clip.
    clip_ai_max_tokens: int = 40_000
    clip_ai_max_input_tokens: int = 24_000

    # Metadata enrichment (SPEC §3.4). ENRICH_ON_UPLOAD queues an ``enrich`` job per new book.
    enrich_on_upload: bool = True
    metadata_timeout_seconds: float = 8.0

    # Authentication (SPEC §3.8). Unset follows first-run setup stored in SQLite settings.
    auth_mode: Literal["password", "none"] | None = None
    session_ttl_days: int = 30
    auth_rate_limit_max: int = 10
    auth_rate_limit_window_seconds: int = 300

    @field_validator("auth_mode", mode="before")
    @classmethod
    def _empty_auth_mode(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip().lower() if isinstance(value, str) else value

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def sqlalchemy_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'alexandria.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
