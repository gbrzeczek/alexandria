"""Runtime configuration, read from ``ALEXANDRIA_*`` environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

SUPPORTED_FORMATS: tuple[str, ...] = ("epub", "mobi", "azw3", "pdf", "fb2", "docx", "rtf", "txt")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALEXANDRIA_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    database_url: str | None = None
    static_dir: Path | None = None
    max_upload_bytes: int = 512 * 1024 * 1024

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
