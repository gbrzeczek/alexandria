"""Open Library search API: English and ISBN fallback, covers (covers.openlibrary.org).

Their guidelines ask for an identifying User-Agent, caching, and at most one request per second
for anonymous clients; we send one search per lookup, never bulk downloads.
"""

from typing import Any

from app.services.metadata.fields import Metadata, isbn13, join_authors
from app.services.metadata.http import PoliteClient
from app.services.metadata.providers.base import Candidate, Query

API = "https://openlibrary.org/search.json"
FIELDS = "key,title,subtitle,author_name,first_publish_year,isbn,language,cover_i,publisher"


def parse(payload: Any, query: Query | None = None) -> list[Candidate]:
    out = []
    for doc in (payload or {}).get("docs") or [] if isinstance(payload, dict) else []:
        isbns = [i for i in (isbn13(x) for x in doc.get("isbn") or []) if i]
        isbn = query.isbn if query and query.isbn in isbns else (isbns[0] if isbns else None)
        langs = doc.get("language") or []
        language = None
        if query and query.language:
            want = {"pl": "pol", "en": "eng"}.get(query.language, query.language)
            language = query.language if want in langs else None
        language = language or (langs[0] if len(langs) == 1 else None)
        title = doc.get("title")
        if title and doc.get("subtitle") and len(doc["subtitle"]) < 80:
            title = f"{title}. {doc['subtitle']}"
        cover = (
            f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-L.jpg"
            if doc.get("cover_i")
            else None
        )
        publishers = doc.get("publisher") or []
        out.append(
            Candidate(
                provider="open_library",
                provider_label="Open Library",
                provider_id=str(doc.get("key")),
                meta=Metadata(
                    title=title,
                    author=join_authors(doc.get("author_name") or []),
                    published_year=doc.get("first_publish_year"),
                    isbn=isbn,
                    language=language,
                    publisher=publishers[0] if len(publishers) == 1 else None,
                ),
                cover_url=cover,
                url=f"https://openlibrary.org{doc['key']}" if doc.get("key") else None,
            ).normalized()
        )
    return out


class OpenLibrary:
    name = "open_library"
    label = "Open Library"
    interval = 1.0

    def search(self, http: PoliteClient, query: Query, limit: int) -> list[Candidate]:
        attempts: list[dict[str, str | int]] = []
        if query.isbn:
            attempts.append({"isbn": query.isbn})
        if query.title:
            params: dict[str, str | int] = {"title": query.title}
            if query.author:
                params["author"] = query.author.split(",")[0]
            attempts.append(params)
        for params in attempts:
            r = http.get(
                self.name,
                API,
                {**params, "fields": FIELDS, "limit": max(limit, 5)},
                interval=self.interval,
            )
            if r.status_code != 200:
                continue
            found = [c for c in parse(r.json(), query) if c.meta.title]
            if found:
                return found
        return []
