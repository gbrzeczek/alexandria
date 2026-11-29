"""Google Books volumes API (no key needed at this volume): English and ISBN fallback, covers."""

import re
from typing import Any

from app.services.metadata.fields import Metadata, isbn13, join_authors
from app.services.metadata.http import PoliteClient
from app.services.metadata.providers.base import Candidate, Query

API = "https://www.googleapis.com/books/v1/volumes"


def _cover(links: dict[str, str]) -> str | None:
    url = (
        links.get("extraLarge")
        or links.get("large")
        or links.get("medium")
        or links.get("thumbnail")
    )
    if not url:
        return None
    url = url.replace("&edge=curl", "")
    return re.sub(r"zoom=\d", "zoom=1", url)


def parse(payload: Any) -> list[Candidate]:
    out = []
    for item in (payload or {}).get("items") or [] if isinstance(payload, dict) else []:
        info = item.get("volumeInfo") or {}
        isbn = None
        for ident in info.get("industryIdentifiers") or []:
            if ident.get("type") in ("ISBN_13", "ISBN_10"):
                isbn = isbn or isbn13(ident.get("identifier"))
        title = info.get("title")
        if title and info.get("subtitle") and len(info["subtitle"]) < 80:
            title = f"{title}. {info['subtitle']}"
        meta = Metadata(
            title=title,
            author=join_authors(info.get("authors") or []),
            publisher=info.get("publisher"),
            published_year=info.get("publishedDate"),
            isbn=isbn,
            language=info.get("language"),
            description=info.get("description"),
        )
        out.append(
            Candidate(
                provider="google_books",
                provider_label="Google Books",
                provider_id=str(item.get("id")),
                meta=meta,
                cover_url=_cover(info.get("imageLinks") or {}),
                url=info.get("canonicalVolumeLink") or info.get("infoLink"),
            ).normalized()
        )
    return out


class GoogleBooks:
    name = "google_books"
    label = "Google Books"
    interval = 1.0

    def search(self, http: PoliteClient, query: Query, limit: int) -> list[Candidate]:
        attempts = []
        if query.isbn:
            attempts.append(f"isbn:{query.isbn}")
        if query.title:
            q = f'intitle:"{query.title}"'
            if query.author:
                q += f' inauthor:"{query.author.split(",")[0].split()[-1]}"'
            attempts.append(q)
        for q in attempts:
            params: dict[str, str | int] = {
                "q": q,
                "maxResults": max(limit, 5),
                "printType": "books",
            }
            r = http.get(self.name, API, params, interval=self.interval)
            if r.status_code != 200:
                continue
            found = [c for c in parse(r.json()) if c.meta.title]
            if found:
                return found
        return []
