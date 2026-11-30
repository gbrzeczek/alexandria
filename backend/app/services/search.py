"""FTS5 index maintenance and query building for ``books_fts``.

The index stores diacritic-folded text (see :func:`app.core.text.fold`) keyed by ``books.id``,
so ``lodz`` finds ``Łódź`` and vice versa.
"""

import re
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.text import fold

_TOKEN = re.compile(r"\w+", re.UNICODE)


def _f(value: str | None) -> str:
    return fold(value) if value else ""


def index_books(session: Session, book_ids: Iterable[int]) -> None:
    ids = list(book_ids)
    if not ids:
        return
    unindex_books(session, ids)
    rows = session.execute(
        text(
            "SELECT b.id, b.title, b.author, b.series, b.isbn, a.original_filename, b.notes "
            "FROM books b JOIN book_assets a ON a.id = b.asset_id "
            "WHERE b.deleted_at IS NULL AND b.id IN (SELECT value FROM json_each(:ids))"
        ),
        {"ids": _json_ids(ids)},
    ).all()
    if not rows:
        return
    session.execute(
        text(
            "INSERT INTO books_fts(rowid, title, author, series, isbn, original_filename, notes) "
            "VALUES (:id, :title, :author, :series, :isbn, :filename, :notes)"
        ),
        [
            {
                "id": r[0],
                "title": _f(r[1]),
                "author": _f(r[2]),
                "series": _f(r[3]),
                "isbn": _f(r[4]),
                "filename": _f(r[5]),
                "notes": _f(r[6]),
            }
            for r in rows
        ],
    )


def unindex_books(session: Session, book_ids: Iterable[int]) -> None:
    ids = list(book_ids)
    if ids:
        session.execute(
            text("DELETE FROM books_fts WHERE rowid IN (SELECT value FROM json_each(:ids))"),
            {"ids": _json_ids(ids)},
        )


def match_expression(query: str) -> str | None:
    """Turn free text into an FTS5 MATCH expression: every token must prefix-match."""
    tokens = _TOKEN.findall(fold(query))
    if not tokens:
        return None
    return " ".join(f'"{t}"*' for t in tokens)


def _json_ids(ids: list[int]) -> str:
    return "[" + ",".join(str(int(i)) for i in ids) + "]"
