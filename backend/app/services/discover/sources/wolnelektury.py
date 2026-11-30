"""Wolne Lektury (wolnelektury.pl): Polish public-domain literature and freely licensed
translations, published by Fundacja Nowoczesna Polska.

The catalogue is ``/api/parent_books/``: every top-level work (about 2,500), without the individual
poems and chapters of collections, which are listed as whole books. It has no ETag, so an unchanged
catalogue is recognised by its SHA-256. File links come from the book's detail call
(``/api/books/<slug>/``) at fetch time.
"""

import json
from datetime import timedelta
from urllib.parse import urljoin

from app.models import DiscoverEntry, DiscoverSource
from app.services.discover.base import Catalogue, Download, Entry, SyncContext
from app.services.discover.sources.util import CATALOGUE_MAX_BYTES, sha256_file
from app.services.metadata.fields import normalize_language
from app.services.metadata.http import FetchError, PoliteClient

API = "https://wolnelektury.pl/api"
CATALOGUE_URL = f"{API}/parent_books/"
MEDIA = "https://wolnelektury.pl/media/"
LICENSE = "Public domain or a free licence"
# What the detail call lists for every book; ``html`` and ``xml`` are not ebooks.
FORMATS = ["epub", "mobi", "fb2", "txt", "pdf"]
DETAIL_TTL = timedelta(days=1)


class WolneLektury:
    kind = "wolnelektury"
    interval = 1.0

    def sync(self, http: PoliteClient, source: DiscoverSource, ctx: SyncContext) -> Catalogue:
        path = ctx.work_dir / "wolnelektury.json"
        res = http.download(
            self.kind,
            CATALOGUE_URL,
            path,
            max_bytes=CATALOGUE_MAX_BYTES,
            interval=self.interval,
            headers={"Accept": "application/json"},
            check=ctx.check,
        )
        if res.status_code != 200:
            raise FetchError(f"The catalogue answered HTTP {res.status_code}")
        etag = f"sha256:{sha256_file(path)}"
        if etag == source.etag:
            return Catalogue(None, etag)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise FetchError("The catalogue is not valid JSON") from exc
        if not isinstance(data, list):
            raise FetchError("The catalogue has an unexpected shape")
        return Catalogue([e for e in (parse(item) for item in data) if e], etag)

    def formats(self, entry: DiscoverEntry) -> list[str]:
        return list(FORMATS)

    def _detail(self, http: PoliteClient, entry: DiscoverEntry) -> dict[str, object]:
        url = entry.detail_url or f"{API}/books/{entry.source_id}/"
        res = http.get(self.kind, url, interval=self.interval, ttl=DETAIL_TTL)
        if res.status_code == 404:
            raise FetchError("Wolne Lektury no longer lists this book")
        data = res.json()
        if not isinstance(data, dict):
            raise FetchError("Wolne Lektury answered with an unexpected shape")
        return data

    def downloads(
        self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry, fmt: str
    ) -> list[Download]:
        url = self._detail(http, entry).get(fmt)
        if not isinstance(url, str) or not url.startswith("https://"):
            return []
        return [Download(url, fmt, self.kind)]

    def cover(self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry) -> str | None:
        url = self._detail(http, entry).get("cover")
        return url if isinstance(url, str) and url.startswith("https://") else entry.cover_url

    def page_url(self, source_id: str) -> str | None:
        return f"https://wolnelektury.pl/katalog/lektura/{source_id}/"


def _text(item: dict[str, object], key: str) -> str | None:
    value = item.get(key)
    return value.strip() or None if isinstance(value, str) else None


def _media(path: str | None) -> str | None:
    if not path:
        return None
    url = urljoin(MEDIA, path)
    return url if url.startswith("https://wolnelektury.pl/") else None


def parse(item: object) -> Entry | None:
    if not isinstance(item, dict):
        return None
    slug, title = _text(item, "slug"), _text(item, "title")
    if not slug or not title:
        return None
    subjects = "; ".join(x for x in (_text(item, k) for k in ("kind", "epoch", "genre")) if x)
    # ``parent_books`` gives covers relative to /media/ (``book/cover/lalka.jpg``).
    thumb = _media(
        _text(item, "simple_thumb") or _text(item, "cover_thumb") or _text(item, "cover")
    )
    color = _text(item, "cover_color")
    href = _text(item, "href")
    return Entry(
        source_id=slug[:200],
        title=title,
        author=_text(item, "author"),
        # The list has no language; nearly everything in the library is in Polish.
        language=normalize_language(_text(item, "language") or "pl"),
        subjects=subjects or None,
        license=LICENSE,
        cover_url=thumb,
        cover_color=color if color and len(color) == 7 and color.startswith("#") else None,
        detail_url=href if href and href.startswith(f"{API}/") else None,
    )
