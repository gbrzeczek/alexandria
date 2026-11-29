"""Title and author from noisy filenames.

Handles release tags (``[retail]``, ``(ebook PL)``, ``www.example.pl``), brackets, underscores and
dots used as spaces, format suffixes (``.epub.zip``), ``Author - Title`` and ``Surname, Name -
Title`` patterns, ``Title by Author``, ``Series 03 - Title`` and ``(Series #3)`` / ``(Series, tom
3)`` markers, and shouting or all-lowercase names.
"""

import re
from dataclasses import dataclass

from app.core.config import SUPPORTED_FORMATS

_EXTENSIONS = {*SUPPORTED_FORMATS, "zip", "rar", "7z", "kfx", "azw", "prc", "lit", "djvu", "htmlz"}

_TAG_WORDS = (
    r"retail|e-?book|ebook|epub|mobi|azw3?|kfx|pdf|fb2|docx?|rtf|txt|scan(?:ned)?|ocr(?:ed)?|"
    r"pl|polish|polski|eng?|english|calibre|final|fixed|repack|ver|wersja|"
    r"v\d+(?:\.\d+)*|z-?lib(?:\.org)?|z-?library|libgen|anna'?s\s+archive|ebookpoint|woblink|"
    r"legimi|virtualo|nexto|publio|empik(?:\s*go)?|helion|ibuk|bookrage"
)
_TAG = re.compile(rf"^(?:{_TAG_WORDS})$", re.I)
_DOMAIN = re.compile(
    r"^(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|pl|io|info|eu)$"
)
_BRACKETS = re.compile(r"[\[\(\{]([^\[\]\(\)\{\}]*)[\]\)\}]")
_YEAR = re.compile(r"^(1[5-9]\d\d|20\d\d)$")
_SERIES_MARK = re.compile(
    r"^(?P<series>.+?)[\s,]*(?:#|nr\.?|no\.?|tom|t\.|vol\.?|volume|book|część|cz\.|księga)\s*"
    r"(?P<index>\d{1,3}(?:[.,]\d)?)$",
    re.I,
)
_SERIES_PREFIX = re.compile(r"^(?P<series>\D.*?)\s+(?P<index>\d{1,3})$")
_DASH = re.compile(r"\s+[-–—]+\s+|\s*[–—]\s*")
_BY = re.compile(r"\s+by\s+", re.I)


@dataclass
class FilenameGuess:
    title: str
    author: str | None = None
    series: str | None = None
    series_index: float | None = None
    year: int | None = None


def _strip_extensions(name: str) -> str:
    while "." in name:
        stem, ext = name.rsplit(".", 1)
        if ext.lower() not in _EXTENSIONS or not stem:
            break
        name = stem
    return name


def _is_tag(token: str) -> bool:
    t = token.strip(" .,;:-_+")
    return bool(t) and (bool(_TAG.match(t)) or bool(_DOMAIN.match(t)))


def _strip_edge_tags(text: str) -> str:
    words = text.split()
    while words and _is_tag(words[-1]):
        words.pop()
    while words and _is_tag(words[0]):
        words.pop(0)
    return " ".join(words)


def _namelike(part: str) -> bool:
    """Two to four capitalised words without digits, e.g. ``Bolesław Prus``, ``Le Guin, Ursula``."""
    if re.search(r"\d", part) or len(part) > 48:
        return False
    words = part.replace(",", " ").split()
    if not 2 <= len(words) <= 4:
        return False
    particles = {"de", "von", "van", "der", "la", "le", "di", "da", "du", "del"}
    return all(w[:1].isupper() or w.lower() in particles or re.fullmatch(r"\w\.", w) for w in words)


def _fix_case(text: str, *, name: bool = False) -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters or not (text.isupper() or text.islower()) or len(letters) < 3:
        return text
    if name:
        return " ".join(
            "-".join(p[:1].upper() + p[1:].lower() for p in w.split("-")) for w in text.split()
        )
    lowered = text.lower()
    return lowered[:1].upper() + lowered[1:]


# Common first names, to turn "Sapkowski Andrzej" (a frequent Polish filename order) around.
_FIRST_NAMES_TEXT = """
adam agata agnieszka aleksander aleksandra andrzej anna antoni barbara bartosz bogdan
bolesław boleslaw cyprian czesław czeslaw dariusz dorota elżbieta elzbieta ewa filip
gabriela grzegorz halina henryk hanna ignacy irena iwona jacek jadwiga jakub jan janusz
jarosław jaroslaw jerzy joanna józef jozef juliusz julia jacek kamil karol katarzyna
kazimierz krystyna krzysztof leszek łukasz lukasz maciej magdalena maria marek marta mateusz
michał michal mikołaj mikolaj olga paweł pawel piotr rafał rafal remigiusz ryszard sławomir
slawomir stanisław stanislaw stefan szczepan szymon tadeusz tomasz urszula wacław waclaw
wisława wislawa witold władysław wladyslaw wojciech zbigniew zofia zygmunt george john james
robert william david richard thomas charles mary patricia jennifer linda elizabeth susan
margaret ursula terry stephen neil isaac arthur agatha virginia
"""
_FIRST_NAMES = frozenset(_FIRST_NAMES_TEXT.split())


def _name_order(author: str) -> str:
    if author.count(",") == 1:
        last, first = (p.strip() for p in author.split(","))
        if first and last:
            return f"{first} {last}"
    words = author.split()
    if (
        len(words) == 2
        and words[1].lower() in _FIRST_NAMES
        and words[0].lower() not in _FIRST_NAMES
    ):
        return f"{words[1]} {words[0]}"
    return author


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    return text.strip(" -–—_.,;:+")


def parse_filename(filename: str) -> FilenameGuess:
    original = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem = _strip_extensions(original)
    stem = stem.replace("_", " ").replace("+", " ")
    if " " not in stem and stem.count(".") >= 2:
        stem = stem.replace(".", " ")
    # "Autor-Tytul" without spaces stays as is: hyphenated surnames are common in Polish.

    year: int | None = None
    series: str | None = None
    series_index: float | None = None

    def bracket(m: re.Match[str]) -> str:
        nonlocal year, series, series_index
        inner = m.group(1).strip()
        if _YEAR.match(inner):
            year = year or int(inner)
        elif (sm := _SERIES_MARK.match(inner)) and not _is_tag(sm.group("series")):
            series = series or _clean(sm.group("series"))
            series_index = series_index or float(sm.group("index").replace(",", "."))
        return " "

    while _BRACKETS.search(stem):
        stem = _BRACKETS.sub(bracket, stem)
    stem = _clean(stem)

    parts = [p for p in (_clean(_strip_edge_tags(p)) for p in _DASH.split(stem)) if p]
    author: str | None = None
    if len(parts) >= 2:
        first, last = parts[0], parts[-1]
        if stem.islower() or stem.isupper():
            namelike = lambda p: _namelike(_fix_case(p, name=True))  # noqa: E731
        else:
            namelike = _namelike
        if ("," in first and namelike(first)) or namelike(first) or not namelike(last):
            author, rest = first, parts[1:]
        else:
            author, rest = last, parts[:-1]
        if len(rest) >= 2 and (sm := _SERIES_PREFIX.match(rest[0])):
            series = series or sm.group("series")
            series_index = series_index or float(sm.group("index"))
            rest = rest[1:]
        title = " - ".join(rest)
    else:
        title = parts[0] if parts else ""
        by = _BY.split(title)
        if len(by) == 2 and _namelike(_fix_case(by[1], name=True)):
            title, author = by[0], by[1]

    title = _clean(_strip_edge_tags(title))
    if author is not None:
        author = _clean(_strip_edge_tags(author)) or None
    if not title:
        title = _clean(stem) or original
    return FilenameGuess(
        title=_fix_case(title),
        author=_fix_case(_name_order(author), name=True) if author else None,
        series=_fix_case(series) if series else None,
        series_index=series_index,
        year=year,
    )
