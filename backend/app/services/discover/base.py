"""What a Discover source provides (SPEC §3.10): its catalogue, and where an entry's files are.

A source never searches remotely: ``sync`` downloads the whole catalogue (metadata only) into
``discover_entries``, and Discover searches that local copy. Files are resolved and downloaded only
when the operator adds a book (the ``fetch`` job).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from app.models import DiscoverEntry, DiscoverSource
from app.services.metadata.fields import Metadata
from app.services.metadata.http import PoliteClient

# Formats Discover offers, best first (EPUB needs no conversion).
FORMAT_PREFERENCE = ("epub", "fb2", "mobi", "azw3", "txt", "pdf")


@dataclass
class Entry:
    """One catalogue record as a source parsed it."""

    source_id: str
    title: str
    author: str | None = None
    author_death_year: int | None = None
    language: str | None = None
    year: int | None = None
    isbn: str | None = None
    subjects: str | None = None
    license: str | None = None
    cover_url: str | None = None
    cover_color: str | None = None
    image_url: str | None = None
    formats: dict[str, str] = field(default_factory=dict)
    detail_url: str | None = None


@dataclass
class Catalogue:
    """The result of a sync. ``entries`` is ``None`` when the catalogue has not changed."""

    entries: list[Entry] | None
    etag: str | None
    # True when the sync stopped at its limit before the end of the catalogue.
    partial: bool = False


@dataclass
class Download:
    """A place an entry's file can be fetched from, tried in order."""

    url: str
    format: str
    provider: str  # PoliteClient spacing key


@dataclass
class SyncContext:
    """What ``sync`` gets from the job: a scratch directory, logging, cancellation."""

    work_dir: Path
    log: Callable[[str], None]
    check: Callable[[], None]
    max_bytes: int


class Source(Protocol):
    kind: str
    # Seconds between requests to this source (shared by all jobs in this process).
    interval: float

    def sync(self, http: PoliteClient, source: DiscoverSource, ctx: SyncContext) -> Catalogue: ...

    def formats(self, entry: DiscoverEntry) -> list[str]:
        """Formats offered for ``entry``, best first."""
        ...

    def downloads(
        self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry, fmt: str
    ) -> list[Download]:
        """Where to get ``entry`` in ``fmt``, in the order to try."""
        ...

    def cover(self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry) -> str | None:
        """The best cover image for a fetched book (may differ from the search thumbnail)."""
        ...

    def page_url(self, source_id: str) -> str | None:
        """The book's page on the source's website."""
        ...


def config(source: DiscoverSource) -> dict[str, object]:
    try:
        value = json.loads(source.config_json or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def entry_formats(entry: DiscoverEntry) -> dict[str, str]:
    try:
        value = json.loads(entry.formats_json or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def seed(entry: DiscoverEntry) -> Metadata:
    """The entry's metadata as a book's (applied with source ``provider:<source>``)."""
    return Metadata(
        title=entry.title,
        author=entry.author,
        language=entry.language,
        isbn=entry.isbn,
        published_year=entry.year,
    )


def ordered(formats: list[str]) -> list[str]:
    known = [f for f in FORMAT_PREFERENCE if f in formats]
    return known + [f for f in formats if f not in known]


def eu_note(entry: DiscoverEntry, year: int) -> bool:
    """Whether to say "may still be protected in the EU".

    There, a work is free from 1 January of the 71st year after the author's death. Only sources
    that are public domain by US rules (Gutenberg) need the note.
    """
    if entry.source != "gutenberg":
        return False
    return entry.author_death_year is None or year < entry.author_death_year + 71
