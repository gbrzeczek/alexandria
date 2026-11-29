"""How well a provider candidate matches the book, and when a match is confident enough to apply
without asking."""

import re
from difflib import SequenceMatcher

from app.core.text import fold
from app.services.metadata.providers.base import Candidate, Query

CONFIDENT = 0.9
# Fields that describe one edition. A match found by title and author (not ISBN) says nothing about
# which edition the file is, so automatic apply leaves these to the operator.
EDITION_FIELDS = frozenset({"isbn", "publisher", "published_year", "series", "series_index"})


def _words(text: str | None) -> list[str]:
    return re.findall(r"\w+", fold(text or ""))


def title_similarity(a: str | None, b: str | None) -> float:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    ratio = SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio()
    # "Lalka" vs "Lalka. T. 1": one title contained in the other is a strong signal.
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if long_[: len(short)] == short:
        ratio = max(ratio, 0.92 if len(long_) - len(short) <= 3 else 0.8)
    return ratio


def author_similarity(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    surnames_a = {_words(n)[-1] for n in a.split(",") if _words(n)}
    surnames_b = {_words(n)[-1] for n in b.split(",") if _words(n)}
    if surnames_a & surnames_b:
        return 1.0
    return SequenceMatcher(None, " ".join(_words(a)), " ".join(_words(b))).ratio()


def score(query: Query, c: Candidate) -> float:
    title = title_similarity(query.title, c.meta.title)
    if query.isbn and c.meta.isbn == query.isbn:
        return round(max(0.97, title), 3) if title >= 0.5 or not query.title else 0.9
    if query.author:
        value = 0.62 * title + 0.38 * author_similarity(query.author, c.meta.author)
    else:
        value = 0.88 * title
    if query.language and c.meta.language and c.meta.language != query.language:
        value *= 0.85
    return round(value, 3)


def _completeness(c: Candidate) -> float:
    """A tiny tie-breaker: among equally good matches, prefer records with more to offer."""
    m = c.meta
    return 0.01 * sum(bool(x) for x in (c.cover_url, m.description, m.isbn, m.publisher)) / 4


def isbn_match(query: Query, c: Candidate) -> bool:
    return bool(query.isbn) and c.meta.isbn == query.isbn


def rank_candidates(
    query: Query, candidates: list[Candidate], per_provider: int = 2
) -> list[Candidate]:
    for c in candidates:
        c.score = score(query, c)
        if query.language and c.meta.language and c.meta.language != query.language and not c.note:
            c.note = "Other language"
    kept: list[Candidate] = []
    counts: dict[str, int] = {}
    seen: set[tuple[str, ...]] = set()
    for c in sorted(candidates, key=lambda c: -(c.score + _completeness(c))):
        m = c.meta
        # Catalogues list reprints as separate records; identical-looking ones add nothing.
        title, author, publisher = (
            fold(m.title or ""),
            fold(m.author or ""),
            fold(m.publisher or ""),
        )
        same = (c.provider, title, author, publisher, str(m.published_year))
        key = (c.provider, c.provider_id)
        if key in seen or same in seen or counts.get(c.provider, 0) >= per_provider:
            continue
        seen.update((key, same))
        counts[c.provider] = counts.get(c.provider, 0) + 1
        kept.append(c)
    return kept


def confident(candidates: list[Candidate]) -> Candidate | None:
    best = candidates[0] if candidates else None
    return best if best is not None and best.score >= CONFIDENT else None
