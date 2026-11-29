"""Book metadata fields, normalisation and where each value came from.

Each ``books`` row records a source per field in ``metadata_sources``. Automatic steps only replace
a value whose source ranks lower than their own, so an operator's edit is never overwritten by a
lookup, and a title read from the EPUB is not replaced by a fuzzy provider match.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from typing import Any

from app.core.text import fold, title_from_filename

FIELDS: tuple[str, ...] = (
    "title",
    "author",
    "series",
    "series_index",
    "language",
    "isbn",
    "published_year",
    "publisher",
    "description",
)

# filename < ai < provider < embedded < applied (chosen by the operator) < user (typed by hand).
SOURCE_RANK: dict[str, int] = {
    "filename": 0,
    "ai": 1,
    "provider": 2,
    "embedded": 3,
    "applied": 8,
    "user": 9,
}


def rank(source: str | None) -> int:
    if source is None:
        return SOURCE_RANK["user"]
    return SOURCE_RANK.get(source.split(":", 1)[0], SOURCE_RANK["user"])


@dataclass
class Metadata:
    title: str | None = None
    author: str | None = None
    series: str | None = None
    series_index: float | None = None
    language: str | None = None
    isbn: str | None = None
    published_year: int | None = None
    publisher: str | None = None
    description: str | None = None

    def merged(self, other: "Metadata") -> "Metadata":
        """``self`` with empty fields filled from ``other``."""
        values = {f.name: getattr(self, f.name) for f in fields(self)}
        for name, value in values.items():
            if _empty(value):
                values[name] = getattr(other, name)
        return Metadata(**values)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if not _empty(v)}

    def is_empty(self) -> bool:
        return not self.to_dict()


def _empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# --- Normalisation -------------------------------------------------------------------------

_LANGS = {
    "pl": "pl",
    "pol": "pl",
    "polski": "pl",
    "polish": "pl",
    "en": "en",
    "eng": "en",
    "english": "en",
    "angielski": "en",
    "de": "de",
    "ger": "de",
    "deu": "de",
    "niemiecki": "de",
    "german": "de",
    "fr": "fr",
    "fre": "fr",
    "fra": "fr",
    "francuski": "fr",
    "french": "fr",
    "ru": "ru",
    "rus": "ru",
    "rosyjski": "ru",
    "russian": "ru",
    "es": "es",
    "spa": "es",
    "hiszpański": "es",
    "spanish": "es",
    "it": "it",
    "ita": "it",
    "włoski": "it",
    "italian": "it",
    "cs": "cs",
    "cze": "cs",
    "ces": "cs",
    "czeski": "cs",
    "uk": "uk",
    "ukr": "uk",
    "ukraiński": "uk",
}


def normalize_language(value: str | None) -> str | None:
    """``pol``, ``polski``, ``pl-PL``, ``Polish`` → ``pl``; unknown codes are kept short."""
    if not value:
        return None
    v = value.strip().lower().replace("_", "-")
    if not v or v in ("und", "mul", "zxx"):
        return None
    if v in _LANGS:
        return _LANGS[v]
    base = v.split("-", 1)[0]
    if base in _LANGS:
        return _LANGS[base]
    return base[:16] if re.fullmatch(r"[a-z]{2,3}", base) else None


def isbn13(value: str | None) -> str | None:
    """A valid ISBN as 13 digits (ISBN-10 converted), or ``None``."""
    if not value:
        return None
    digits = re.sub(r"[^0-9Xx]", "", value).upper()
    if len(digits) == 10 and re.fullmatch(r"\d{9}[\dX]", digits):
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(digits))
        if total % 11:
            return None
        core = "978" + digits[:9]
    elif len(digits) == 13 and digits.isdigit() and digits.startswith(("978", "979")):
        core = digits[:12]
    else:
        return None
    check = (10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(core)) % 10) % 10
    full = core + str(check)
    return full if len(digits) == 10 or full == digits else None


_ISBN_RE = re.compile(r"(?:97[89][-\s]?)?(?:\d[-\s]?){9}[\dXx]\b")


def find_isbns(text: str) -> list[str]:
    """Valid ISBNs in running text, those labelled "ISBN" first."""
    labelled, other = [], []
    for m in _ISBN_RE.finditer(text):
        found = isbn13(m.group(0))
        if not found:
            continue
        before = text[max(0, m.start() - 12) : m.start()].lower()
        (labelled if "isbn" in before else other).append(found)
    return list(dict.fromkeys(labelled + other))


_DATES = re.compile(r"\s*\(?\b(?:ca\.?\s*)?\d{3,4}\s*-\s*(?:\d{3,4})?\s*\)?\.?$")
_ROLE = re.compile(r"\s*\((?:red|tłum|ed|trans|il)[^)]*\)\s*$", re.I)


def person_name(raw: str | None) -> str | None:
    """``Prus, Bolesław (1847-1912)`` → ``Bolesław Prus``; ``SAPKOWSKI ANDRZEJ`` keeps its order."""
    if not raw:
        return None
    name = _ROLE.sub("", raw.strip())
    name = _DATES.sub("", name).strip(" ,.;:/")
    if name.count(",") == 1:
        last, first = (p.strip() for p in name.split(","))
        if first and last and not re.search(r"\d", first):
            name = f"{first} {last}"
    name = re.sub(r"\s+", " ", name).strip(" ,.;:/")
    if name.isupper() or name.islower():
        name = " ".join(_cap_name(w) for w in name.split(" "))
    return name or None


def _cap_name(word: str) -> str:
    return "-".join(p[:1].upper() + p[1:].lower() for p in word.split("-"))


def join_authors(names: Iterable[str | None]) -> str | None:
    clean = [n for n in (person_name(x) for x in names) if n]
    unique = list(dict.fromkeys(clean))
    return ", ".join(unique[:4]) or None


def parse_year(value: object) -> int | None:
    if isinstance(value, int):
        return value if 1000 <= value <= 2100 else None
    if not value:
        return None
    m = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", str(value))
    return int(m.group(1)) if m else None


def clean_text(value: str | None, limit: int = 10_000) -> str | None:
    """Plain text from a possibly-HTML description; paragraphs kept as blank lines."""
    if not value:
        return None
    text = value
    if "<" in text and ">" in text:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(text, "html.parser")
        for br in soup.find_all("br"):
            br.replace_with("\n")
        for p in soup.find_all(["p", "div", "li"]):
            p.insert_after("\n\n")
        text = soup.get_text()
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit] or None


_JUNK_TITLE = re.compile(
    r"^(?:microsoft\s+word\s*-|untitled|unknown|document\d*|dokument\d*|bez\s+tytułu|"
    r"title|tytuł|.*\.(?:docx?|pdf|indd|qxd|tex|rtf|odt|txt|html?))$",
    re.I,
)
_JUNK_AUTHOR = re.compile(
    r"^(?:admin(?:istrator)?|user|owner|unknown|nieznany|autor|author|calibre.*|.*@.*)$", re.I
)


def plausible_title(value: str | None) -> bool:
    if not value:
        return False
    v = value.strip()
    return len(v) >= 2 and not v.isdigit() and not _JUNK_TITLE.match(v)


def plausible_author(value: str | None) -> bool:
    if not value:
        return False
    v = value.strip()
    return len(v) >= 2 and not _JUNK_AUTHOR.match(v) and not v.isdigit()


def normalize(meta: Metadata) -> Metadata:
    """Trim, normalise codes and drop implausible values."""
    title = re.sub(r"\s+", " ", meta.title).strip(" /:;,") if meta.title else None
    author = meta.author.strip() if meta.author else None
    series_index = meta.series_index
    if series_index is not None and not (0 <= series_index < 10_000):
        series_index = None
    return Metadata(
        title=title if plausible_title(title) else None,
        author=author if plausible_author(author) else None,
        series=(meta.series or "").strip(" ,.;:/") or None,
        series_index=series_index,
        language=normalize_language(meta.language),
        isbn=isbn13(meta.isbn),
        published_year=parse_year(meta.published_year),
        publisher=(re.sub(r"\s+", " ", meta.publisher).strip(" ,.;:/[]\"„”“'") or None)
        if meta.publisher
        else None,
        description=clean_text(meta.description),
    )


# --- Sources on a books row ----------------------------------------------------------------


def read_sources(raw: str | None) -> dict[str, str]:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def dump_sources(sources: dict[str, str]) -> str:
    return json.dumps(sources, ensure_ascii=False, sort_keys=True)


def source_of(book: Any, field: str, sources: dict[str, str]) -> str | None:
    """The recorded source, guessing ``filename`` for titles of books added before sources."""
    if field in sources:
        return sources[field]
    value = getattr(book, field)
    if _empty(value):
        return None
    if field == "title" and value == title_from_filename(book.asset.original_filename):
        return "filename"
    return "user"


def apply_auto(book: Any, meta: Metadata, source: str) -> list[str]:
    """Fill or improve fields on ``book`` from ``meta`` where ``source`` outranks the current one.

    Returns the names of the fields that changed.
    """
    sources = read_sources(book.metadata_sources)
    new_rank = rank(source)
    changed: list[str] = []
    for name in FIELDS:
        value = getattr(meta, name)
        if _empty(value):
            continue
        current = getattr(book, name)
        cur_source = source_of(book, name, sources)
        if _empty(current) or (cur_source is not None and rank(cur_source) < new_rank):
            if current != value:
                setattr(book, name, value)
                changed.append(name)
            sources[name] = source
        elif current == value and rank(cur_source) < new_rank:
            sources[name] = source
    book.metadata_sources = dump_sources(sources)
    return changed


def apply_chosen(book: Any, values: dict[str, Any], source: str) -> list[str]:
    """Apply values the operator picked (any field, overwriting); marks them ``applied:…``."""
    sources = read_sources(book.metadata_sources)
    changed = []
    for name, value in values.items():
        if name not in FIELDS:
            continue
        if isinstance(value, str):
            value = value.strip() or None
        if name == "title" and value is None:
            continue
        if getattr(book, name) != value:
            setattr(book, name, value)
            changed.append(name)
        sources[name] = f"applied:{source}" if source else "applied"
    book.metadata_sources = dump_sources(sources)
    return changed


def mark_user(book: Any, names: Iterable[str]) -> None:
    sources = read_sources(book.metadata_sources)
    for name in names:
        if name in FIELDS:
            sources[name] = "user"
    book.metadata_sources = dump_sources(sources)


def same_text(a: str | None, b: str | None) -> bool:
    return fold(a or "").strip() == fold(b or "").strip()
