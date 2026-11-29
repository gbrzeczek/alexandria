"""What every metadata provider returns, and the interface the enrich job calls."""

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from app.services.metadata.fields import Metadata, normalize
from app.services.metadata.http import PoliteClient


@dataclass
class Query:
    title: str | None = None
    author: str | None = None
    isbn: str | None = None
    language: str | None = None

    def text(self) -> str:
        return " ".join(p for p in (self.title, self.author) if p)


@dataclass
class Candidate:
    provider: str
    provider_label: str
    provider_id: str
    meta: Metadata = field(default_factory=Metadata)
    cover_url: str | None = None
    url: str | None = None
    score: float = 0.0
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["meta"] = self.meta.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Candidate":
        return cls(**{**data, "meta": Metadata(**data.get("meta", {}))})

    def normalized(self) -> "Candidate":
        self.meta = normalize(self.meta)
        if self.cover_url and self.cover_url.startswith("http://"):
            self.cover_url = "https://" + self.cover_url[len("http://") :]
        return self


class Provider(Protocol):
    name: str
    label: str
    # Seconds between requests to this provider (shared by all jobs in this process).
    interval: float

    def search(self, http: PoliteClient, query: Query, limit: int) -> list[Candidate]: ...
