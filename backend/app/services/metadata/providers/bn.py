"""Biblioteka Narodowa (``data.bn.org.pl``): authoritative Polish bibliographic records.

Public JSON API, no key, CC0 data. Records carry MARC 21 fields; we read the flattened keys where
they are clean and MARC for the rest (245 title, 100 author, 260/264 publisher, 020 ISBN, 490
series, 520 summary). BN has no covers.
"""

import re
from typing import Any

from app.services.metadata.fields import Metadata, isbn13, person_name
from app.services.metadata.http import PoliteClient
from app.services.metadata.providers.base import Candidate, Query

API = "https://data.bn.org.pl/api/institutions/bibs.json"


def _marc(record: dict[str, Any]) -> dict[str, list[dict[str, list[str]]]]:
    """``{"245": [{"a": [...], "c": [...]}, ...]}`` from BN's list-of-single-key-objects shape."""
    out: dict[str, list[dict[str, list[str]]]] = {}
    for entry in (record.get("marc") or {}).get("fields") or []:
        if not isinstance(entry, dict):
            continue
        for tag, value in entry.items():
            if not isinstance(value, dict):
                continue
            subs: dict[str, list[str]] = {}
            for sub in value.get("subfields") or []:
                for code, text in sub.items():
                    subs.setdefault(code, []).append(str(text))
            out.setdefault(tag, []).append(subs)
    return out


def _first(marc: dict[str, list[dict[str, list[str]]]], tag: str, code: str) -> str | None:
    for f in marc.get(tag, []):
        if f.get(code):
            return f[code][0]
    return None


def _strip(text: str | None) -> str | None:
    if not text:
        return None
    return re.sub(r"\s*[/:;=,.]\s*$", "", text.strip()).strip() or None


def parse(payload: Any) -> list[Candidate]:
    out = []
    for rec in (payload or {}).get("bibs") or [] if isinstance(payload, dict) else []:
        if rec.get("deleted"):
            continue
        marc = _marc(rec)
        title = _strip(_first(marc, "245", "a"))
        subtitle = _strip(_first(marc, "245", "b"))
        if title and subtitle and len(subtitle) < 80:
            title = f"{title}. {subtitle[0].upper()}{subtitle[1:]}"
        if not title:
            title = _strip((rec.get("title") or "").split(" / ")[0])
        # MARC 100 (main author), else the first 700 (added author). BN's flattened "author"
        # key runs every contributor together, so it is not used.
        author = person_name(_first(marc, "100", "a") or _first(marc, "700", "a"))
        publisher = _strip(_first(marc, "264", "b") or _first(marc, "260", "b"))
        isbn = None
        for f in marc.get("020", []):
            for code in ("a", "z"):
                for value in f.get(code, []):
                    isbn = isbn or isbn13(value.split(" ")[0])
        isbn = isbn or isbn13(rec.get("isbnIssn"))
        series = _strip(_first(marc, "490", "a") or _first(marc, "830", "a"))
        index_raw = _first(marc, "490", "v")
        index = None
        if index_raw and (m := re.search(r"\d+", index_raw)):
            index = float(m.group(0))
        meta = Metadata(
            title=title,
            author=author,
            publisher=publisher,
            published_year=rec.get("publicationYear"),
            isbn=isbn,
            language=rec.get("language"),
            series=series,
            series_index=index,
            description=_first(marc, "520", "a"),
        )
        place = (rec.get("placeOfPublication") or "").split(":")[0].strip() or None
        out.append(
            Candidate(
                provider="bn",
                provider_label="Biblioteka Narodowa",
                provider_id=str(rec.get("id")),
                meta=meta,
                note=place,
            ).normalized()
        )
    return out


class BibliotekaNarodowa:
    name = "bn"
    label = "Biblioteka Narodowa"
    interval = 1.0

    def search(self, http: PoliteClient, query: Query, limit: int) -> list[Candidate]:
        attempts: list[dict[str, str | int]] = []
        if query.isbn:
            attempts.append({"isbnIssn": query.isbn})
        if query.title:
            params: dict[str, str | int] = {"title": query.title}
            if query.author:
                params["author"] = query.author.split(",")[0].split()[-1]
            attempts.append(params)
        for params in attempts:
            r = http.get(
                self.name, API, {**params, "limit": max(limit * 3, 10)}, interval=self.interval
            )
            if r.status_code != 200:
                continue
            found = [c for c in parse(r.json()) if c.meta.title]
            if found:
                return found
        return []
