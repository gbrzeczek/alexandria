"""Project Gutenberg: public-domain books (in the USA), mostly English, many other languages.

The catalogue is the daily ``pg_catalog.csv.gz`` dump (Gutenberg asks robots not to crawl the
website; the dump is what it publishes for this). It is requested conditionally, so an unchanged
dump costs one ``304``. Only ``Text`` entries are kept (no audio books).

Book files come from ``<base>/cache/epub/<id>/``, where ``<base>`` is the operator's mirror, if
set, followed by the main site (SPEC §3.10, "Gutenberg mirror").
"""

import csv
import gzip
import io
import re
from urllib.parse import urlsplit

from app.models import DiscoverEntry, DiscoverSource
from app.services.discover.base import Catalogue, Download, Entry, SyncContext, config
from app.services.discover.sources.util import (
    CATALOGUE_MAX_BYTES,
    conditional_headers,
    validator,
)
from app.services.metadata.fields import normalize_language, person_name
from app.services.metadata.http import FetchError, PoliteClient

MAIN = "https://www.gutenberg.org"
CATALOGUE_URL = f"{MAIN}/cache/epub/feeds/pg_catalog.csv.gz"
LICENSE = "Public domain in the USA"
MIRROR_PROVIDER = "gutenberg-mirror"
# Tried in order: EPUB 3 with images, EPUB 2 with images, EPUB without images.
EPUB_FILES = ("pg{id}-images-3.epub", "pg{id}-images.epub", "pg{id}.epub")
TXT_FILES = ("pg{id}.txt",)


class Gutenberg:
    kind = "gutenberg"
    interval = 1.0

    def sync(self, http: PoliteClient, source: DiscoverSource, ctx: SyncContext) -> Catalogue:
        path = ctx.work_dir / "pg_catalog.csv.gz"
        res = http.download(
            self.kind,
            CATALOGUE_URL,
            path,
            max_bytes=CATALOGUE_MAX_BYTES,
            interval=self.interval,
            headers=conditional_headers(source.etag),
            check=ctx.check,
        )
        if res.status_code == 304:
            return Catalogue(None, source.etag)
        if res.status_code != 200:
            raise FetchError(f"The catalogue answered HTTP {res.status_code}")
        try:
            with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
                entries = parse_catalogue(f)
        except (OSError, EOFError, csv.Error, UnicodeDecodeError) as exc:
            raise FetchError("The catalogue file is damaged") from exc
        return Catalogue(entries, validator(res.headers))

    def formats(self, entry: DiscoverEntry) -> list[str]:
        return ["epub", "txt"]

    def downloads(
        self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry, fmt: str
    ) -> list[Download]:
        names = EPUB_FILES if fmt == "epub" else TXT_FILES if fmt == "txt" else ()
        bases: list[tuple[str, str]] = []
        mirror = mirror_url(source)
        if mirror:
            bases.append((mirror, MIRROR_PROVIDER))
        bases.append((MAIN, self.kind))
        book_id = entry.source_id
        return [
            Download(f"{base}/cache/epub/{book_id}/{name.format(id=book_id)}", fmt, provider)
            for base, provider in bases
            for name in names
        ]

    def cover(self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry) -> str | None:
        return entry.cover_url

    def page_url(self, source_id: str) -> str | None:
        return f"{MAIN}/ebooks/{source_id}"


def mirror_url(source: DiscoverSource) -> str | None:
    value = config(source).get("mirror_url")
    return value if isinstance(value, str) and value else None


def normalize_mirror(value: str | None) -> str | None:
    """A mirror base URL as stored (``https://host/path``, no trailing slash), or ``None``.

    Raises ``ValueError`` with a user-facing message for anything else.
    """
    value = (value or "").strip()
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("The mirror must be an http:// or https:// address")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError("The mirror address must not contain a query, fragment or login")
    return value.rstrip("/")


_ROLE = re.compile(r"\s*\[([^\]]+)\]\s*$")
_DATES = re.compile(r"^(?P<name>.*?),\s*(?P<dates>[^,]*\d[^,]*)$")
_DEATH = re.compile(r"-\s*(?:\D*?\s)?(\d{1,4})\??\s*(BCE)?\s*$")
_FULLER = re.compile(r"\s*\([^)]*\)")


def death_year(dates: str) -> int | None:
    """``1775-1817`` → 1817; ``427? BCE-347? BCE`` → -347; ``1888-`` or ``active 1600`` → None."""
    m = _DEATH.search(dates.strip())
    if not m:
        return None
    year = int(m.group(1))
    return -year if m.group(2) else year


def parse_authors(value: str) -> tuple[str | None, int | None]:
    """``Austen, Jane, 1775-1817; Brock, C. E. (Charles Edmund), 1870-1938 [Illustrator]`` →
    (``Jane Austen``, 1817). Contributors in brackets only count when there is no author.
    The death year is the latest one, or ``None`` when any author's is unknown."""
    authors: list[tuple[str, int | None]] = []
    others: list[tuple[str, int | None]] = []
    for part in (p.strip() for p in value.split(";")):
        if not part:
            continue
        role_match = _ROLE.search(part)
        role = role_match.group(1).strip().lower() if role_match else None
        part = _ROLE.sub("", part)
        died = None
        m = _DATES.match(part)
        if m:
            part, died = m.group("name"), death_year(m.group("dates"))
        # "Brock, C. E. (Charles Edmund)": the full first names read better than the initials.
        fuller = _FULLER.search(part)
        part = _FULLER.sub("", part)
        if fuller and part.count(",") == 1:
            part = f"{part.split(',')[0]}, {fuller.group(0).strip(' ()')}"
        name = person_name(part)
        if not name:
            continue
        (authors if role in (None, "author") else others).append((name, died))
    chosen = authors or others[:1]
    if not chosen:
        return None, None
    names = ", ".join(dict.fromkeys(n for n, _ in chosen[:4]))
    deaths = [d for _, d in chosen]
    return names, (max(d for d in deaths if d is not None) if None not in deaths else None)


def _clean(value: str | None) -> str | None:
    if not value:
        return None
    return re.sub(r"\s+", " ", value).strip() or None


def parse_catalogue(stream: io.TextIOBase | object) -> list[Entry]:
    entries: list[Entry] = []
    for row in csv.DictReader(stream):  # type: ignore[arg-type]
        book_id = (row.get("Text#") or "").strip()
        title = _clean(row.get("Title"))
        if not book_id.isdigit() or not title or (row.get("Type") or "").strip() != "Text":
            continue
        author, died = parse_authors(row.get("Authors") or "")
        language = (row.get("Language") or "").split(";")[0].strip()
        subjects = "; ".join(
            x for x in (_clean(row.get("Subjects")), _clean(row.get("Bookshelves"))) if x
        )
        entries.append(
            Entry(
                source_id=book_id,
                title=title[:1024],
                author=author,
                author_death_year=died,
                language=normalize_language(language),
                subjects=subjects[:4000] or None,
                license=LICENSE,
                cover_url=f"{MAIN}/cache/epub/{book_id}/pg{book_id}.cover.medium.jpg",
            )
        )
    return entries
