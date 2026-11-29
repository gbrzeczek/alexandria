"""Text helpers for Polish/English: diacritic folding, slugs and collation."""

import re
import unicodedata

# Letters that Unicode does not decompose into base + combining mark.
_EXTRA_FOLDS = str.maketrans(
    {"ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ø": "o", "Ø": "O", "ß": "ss"}
)

# Polish alphabetical order; letters not listed sort by their folded form after these.
_PL_ORDER = "aąbcćdeęfghijklłmnńoóprsśtuvwxyzźż"
_PL_RANK = {ch: i for i, ch in enumerate(_PL_ORDER)}


def fold(text: str) -> str:
    """Lowercase and strip diacritics (``Żółć`` → ``zolc``)."""
    decomposed = unicodedata.normalize("NFKD", text.translate(_EXTRA_FOLDS))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")
    return slug or "library"


def polish_sort_key(text: str) -> tuple[tuple[int, int, str], ...]:
    """Sort key that orders ``ą`` after ``a``, ``ł`` after ``l`` etc., case-insensitively."""
    key: list[tuple[int, int, str]] = []
    for ch in text.casefold():
        rank = _PL_RANK.get(ch)
        if rank is not None:
            key.append((0, rank, ""))
        elif ch.isdigit():
            key.append((-1, int(ch), ""))
        elif ch.isalpha():
            key.append((1, 0, fold(ch)))
        else:
            key.append((-2, 0, ch))
    return tuple(key)


def collate_pl(a: str, b: str) -> int:
    ka, kb = polish_sort_key(a), polish_sort_key(b)
    return (ka > kb) - (ka < kb)


_RELEASE_NOISE = re.compile(r"[\[\(][^\]\)]*[\]\)]")


def title_from_filename(filename: str) -> str:
    """Best-effort title from a filename. Milestone 3 replaces this with real metadata."""
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    stem = _RELEASE_NOISE.sub(" ", stem)
    stem = re.sub(r"[_\.]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" -")
    return stem or filename
