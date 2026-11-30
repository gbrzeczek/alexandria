"""Discover search over the local catalogue index (SPEC §3.10). Never touches the network.

When a query is given, results come from ``discover_fts`` (diacritic-folded, every word
prefix-matched): whole-word matches first, then by BM25. When the query is blank, entries are
browsed across the enabled sources interleaved round-robin, preferring well-described works with
authors and covers (and classic low-ID works on Project Gutenberg). Each result says whether the
active library already holds the book: exactly, when Discover fetched it (``books.source_ref``),
else by ISBN or a confident title + author-surname match against the library's own full-text index.
"""

import re
from datetime import date

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.text import fold
from app.models import Book, DiscoverEntry, DiscoverSource
from app.schemas import DiscoverPage, DiscoverResult
from app.services.discover.base import entry_formats, eu_note, ordered
from app.services.discover.sources import SOURCES
from app.services.metadata.scoring import author_similarity, title_similarity
from app.services.search import match_expression

MATCH_SCORE = 0.9
_WORD = re.compile(r"\w+")


def search(
    session: Session,
    q: str,
    *,
    library_id: int | None = None,
    sources: list[str] | None = None,
    language: str | None = None,
    limit: int = 30,
    offset: int = 0,
) -> DiscoverPage:
    enabled = {
        s.name: s
        for s in session.scalars(select(DiscoverSource).where(DiscoverSource.enabled))
        if not sources or s.name in sources
    }
    pending = [s.name for s in enabled.values() if s.synced_at is None]
    if not enabled:
        return DiscoverPage(items=[], total=0, pending_sources=pending)

    params: dict[str, object] = {
        "sources": "[" + ",".join(f'"{n}"' for n in enabled) + "]",
    }
    common_where = ["e.source IN (SELECT value FROM json_each(:sources))"]
    if language:
        common_where.append("e.language = :language")
        params["language"] = language.lower()[:16]

    if not q.strip():
        where_sql = " AND ".join(common_where)
        total = session.execute(
            text(f"SELECT count(*) FROM discover_entries e WHERE {where_sql}"), params
        ).scalar_one()
        ids = [
            r[0]
            for r in session.execute(
                text(
                    "WITH ranked AS ("
                    "  SELECT e.id, e.source, "
                    "    ROW_NUMBER() OVER ("
                    "      PARTITION BY e.source "
                    "      ORDER BY "
                    "        (e.author IS NOT NULL AND e.author != '') DESC, "
                    "        (e.cover_url IS NOT NULL) DESC, "
                    "        (e.subjects IS NOT NULL AND e.subjects != '') DESC, "
                    "        CASE WHEN e.source = 'gutenberg' THEN CAST(e.source_id AS INTEGER) "
                    "             ELSE 0 END ASC, "
                    "        e.title COLLATE NOCASE ASC, "
                    "        e.id ASC"
                    "    ) AS rn "
                    f"  FROM discover_entries e WHERE {where_sql}"
                    ") "
                    "SELECT id FROM ranked ORDER BY rn ASC, source ASC, id ASC "
                    "LIMIT :limit OFFSET :offset"
                ),
                {**params, "limit": limit, "offset": offset},
            )
        ]
    else:
        match = match_expression(q)
        if match is None:
            return DiscoverPage(items=[], total=0, pending_sources=pending)
        where = ["discover_fts MATCH :match", *common_where]
        params["match"] = match
        base = (
            "FROM discover_fts JOIN discover_entries e ON e.id = discover_fts.rowid "
            f"WHERE {' AND '.join(where)}"
        )
        total = session.execute(text(f"SELECT count(*) {base}"), params).scalar_one()
        ids = [
            r[0]
            for r in session.execute(
                text(
                    f"SELECT e.id {base} "
                    # Whole-word matches first ("pan tadeusz" is not "Pani … / Tadeusz …"), then
                    # BM25 with titles and authors weighted alike, subjects lightly.
                    "ORDER BY e.id IN ("
                    "  SELECT rowid FROM discover_fts WHERE discover_fts MATCH :exact"
                    ") DESC, bm25(discover_fts, 4.0, 4.0, 1.0), e.title "
                    "LIMIT :limit OFFSET :offset"
                ),
                {**params, "exact": match.replace('"*', '"'), "limit": limit, "offset": offset},
            )
        ]
    if not ids:
        return DiscoverPage(items=[], total=total, pending_sources=pending)

    by_id = {
        e.id: e for e in session.scalars(select(DiscoverEntry).where(DiscoverEntry.id.in_(ids)))
    }
    entries = [by_id[i] for i in ids if i in by_id]
    owned = in_library(session, library_id, entries) if library_id is not None else {}
    year = date.today().year
    items = []
    for e in entries:
        source = enabled[e.source]
        impl = SOURCES.get(source.kind)
        items.append(
            DiscoverResult(
                id=e.id,
                source=e.source,
                source_label=source.label,
                source_id=e.source_id,
                title=e.title,
                author=e.author,
                author_death_year=e.author_death_year,
                language=e.language,
                year=e.year,
                subjects=e.subjects,
                license=e.license,
                cover_url=e.cover_url,
                cover_color=e.cover_color,
                formats=ordered(impl.formats(e) if impl else list(entry_formats(e))),
                url=(impl.page_url(e.source_id) if impl else None) or e.detail_url,
                eu_note=eu_note(e, year),
                in_library_book_id=owned.get(e.id),
            )
        )
    return DiscoverPage(items=items, total=total, pending_sources=pending)


def in_library(session: Session, library_id: int, entries: list[DiscoverEntry]) -> dict[int, int]:
    """``{entry id: book id}`` for entries the library already holds."""
    found: dict[int, int] = {}
    refs = {f"{e.source}:{e.source_id}": e.id for e in entries}
    for book_id, ref in session.execute(
        select(Book.id, Book.source_ref).where(
            Book.library_id == library_id,
            Book.deleted_at.is_(None),
            Book.source_ref.in_(list(refs)),
        )
    ):
        found.setdefault(refs[ref], book_id)

    isbns = {e.isbn: e.id for e in entries if e.isbn and e.id not in found}
    if isbns:
        for book_id, isbn in session.execute(
            select(Book.id, Book.isbn).where(
                Book.library_id == library_id,
                Book.deleted_at.is_(None),
                Book.isbn.in_(list(isbns)),
            )
        ):
            found.setdefault(isbns[isbn], book_id)

    for e in entries:
        if e.id in found:
            continue
        book_id = _similar_book(session, library_id, e)
        if book_id is not None:
            found[e.id] = book_id
    return found


def _similar_book(session: Session, library_id: int, entry: DiscoverEntry) -> int | None:
    words = _WORD.findall(fold(entry.title))[:4]
    if not words:
        return None
    match = " ".join(f'title:"{w}"' for w in words)
    candidates = session.execute(
        select(Book.id, Book.title, Book.author)
        .where(
            Book.library_id == library_id,
            Book.deleted_at.is_(None),
            Book.id.in_(
                select(text("rowid"))
                .select_from(text("books_fts"))
                .where(text("books_fts MATCH :m").bindparams(m=match))
            ),
        )
        .limit(20)
    ).all()
    best, best_score = None, 0.0
    for book_id, title, author in candidates:
        t = title_similarity(entry.title, title)
        value = 0.62 * t + 0.38 * author_similarity(entry.author, author) if entry.author else t
        if value > best_score:
            best, best_score = book_id, value
    return best if best_score >= MATCH_SCORE else None


def count_entries(session: Session, source: str) -> int:
    return (
        session.scalar(
            select(func.count()).select_from(DiscoverEntry).where(DiscoverEntry.source == source)
        )
        or 0
    )
