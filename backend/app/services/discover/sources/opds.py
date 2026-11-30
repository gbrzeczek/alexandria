"""OPDS catalogues (OPDS 1.x Atom feeds) added by the operator or seeded as defaults.

A source's ``config_json`` holds the address the operator gave (``url``) and, optionally, a
``license`` line for entries that state none. A sync starts there; when that is a navigation feed
it follows the subsection most likely to list every book (``sort/new``, then titles such as "All"
or "Latest", acquisition feeds first), then walks the acquisition feed's ``next`` links up to
``MAX_PAGES`` pages / ``MAX_ENTRIES`` books. A catalogue larger than that is indexed in part and
the source is marked ``partial``.

Only free downloads are kept: ``acquisition`` and ``acquisition/open-access`` links in a format
Alexandria ingests. ``buy``, ``borrow``, ``subscribe``, ``sample`` and ``indirect`` links are
ignored, and an entry without a free file is left out. OPDS has no ETag worth trusting, so an
unchanged catalogue is recognised by the SHA-256 of its pages.
"""

import hashlib
import re
from urllib.parse import urljoin, urlsplit

from lxml import etree

from app.core.config import SUPPORTED_FORMATS
from app.core.text import slugify
from app.models import DiscoverEntry, DiscoverSource
from app.services.discover.base import (
    Catalogue,
    Download,
    Entry,
    SyncContext,
    config,
    entry_formats,
    ordered,
)
from app.services.metadata.fields import isbn13, normalize_language, person_name
from app.services.metadata.http import FetchError, PoliteClient

ATOM = "http://www.w3.org/2005/Atom"
DC_TERMS = "http://purl.org/dc/terms/"
DC = "http://purl.org/dc/elements/1.1/"
NS = {"a": ATOM, "dcterms": DC_TERMS, "dc": DC}

MAX_PAGES = 200
MAX_ENTRIES = 50_000
MAX_NAVIGATION_HOPS = 3
PAGE_MAX_BYTES = 20 * 1024 * 1024

ACQUISITION = {"http://opds-spec.org/acquisition", "http://opds-spec.org/acquisition/open-access"}
THUMBNAIL = {
    "http://opds-spec.org/image/thumbnail",
    "http://opds-spec.org/thumbnail",
    "x-stanza-cover-image-thumbnail",
}
IMAGE = {"http://opds-spec.org/image", "http://opds-spec.org/cover", "x-stanza-cover-image"}
MEDIA_TYPES = {
    "application/epub+zip": "epub",
    "application/x-mobipocket-ebook": "mobi",
    "application/x-mobi8-ebook": "azw3",
    "application/vnd.amazon.ebook": "azw3",
    "application/pdf": "pdf",
    "application/x-fictionbook+xml": "fb2",
    "application/fb2": "fb2",
    "text/plain": "txt",
}
# Navigation entries likely to list the whole catalogue, in many languages.
_ALL_BOOKS = re.compile(
    r"\b(all|every|tous|toutes|alle|wszystk|todos|tutti|recent|new|newest|latest|dernières|"
    r"nouveaut|neu|nowo|ostatni|books|livres|ksiazki|książki)",
    re.I,
)

_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, recover=True, huge_tree=False, remove_comments=True
)


class Opds:
    kind = "opds"
    interval = 1.0

    @staticmethod
    def provider(url: str) -> str:
        return f"opds:{urlsplit(url).hostname or 'unknown'}"

    def sync(self, http: PoliteClient, source: DiscoverSource, ctx: SyncContext) -> Catalogue:
        start = config(source).get("url")
        if not isinstance(start, str) or not start.startswith(("http://", "https://")):
            raise FetchError("This catalogue has no address")
        license_line = config(source).get("license")
        default_license = license_line if isinstance(license_line, str) else None

        url = start
        digest = hashlib.sha256()
        entries: dict[str, Entry] = {}
        seen: set[str] = set()
        hops = 0
        pages = 0
        partial = False
        while url:
            if url in seen:
                break
            seen.add(url)
            ctx.check()
            feed = self._page(http, url, ctx, pages)
            pages += 1
            digest.update(etree.tostring(feed))
            found = [e for e in (parse_entry(x, url, default_license) for x in _entries(feed)) if e]
            if not found and not entries:
                nav = navigation_target(feed, url)
                if nav and hops < MAX_NAVIGATION_HOPS:
                    hops += 1
                    ctx.log(f"Following “{nav[1]}” ({nav[0]})")
                    url = nav[0]
                    continue
                raise FetchError("No free books found at this address (is it an OPDS catalogue?)")
            for e in found:
                entries.setdefault(e.source_id, e)
            next_url = _link(feed, "next", url)
            if next_url and (pages >= MAX_PAGES or len(entries) >= MAX_ENTRIES):
                partial = True
                break
            url = next_url or ""
        ctx.log(f"Read {pages} page{'s' if pages != 1 else ''}")
        etag = f"sha256:{digest.hexdigest()}"
        if etag == source.etag and not partial:
            return Catalogue(None, etag)
        return Catalogue(list(entries.values()), etag, partial=partial)

    def _page(self, http: PoliteClient, url: str, ctx: SyncContext, n: int) -> etree._Element:
        dest = ctx.work_dir / f"page-{n}.xml"
        res = http.download(
            self.provider(url),
            url,
            dest,
            max_bytes=PAGE_MAX_BYTES,
            interval=self.interval,
            headers={"Accept": "application/atom+xml, application/xml;q=0.9, */*;q=0.1"},
            check=ctx.check,
        )
        if res.status_code != 200:
            raise FetchError(f"{urlsplit(url).hostname} answered HTTP {res.status_code}")
        try:
            root = etree.fromstring(dest.read_bytes(), _PARSER)
        except etree.XMLSyntaxError as exc:
            raise FetchError("The catalogue is not valid XML") from exc
        finally:
            dest.unlink(missing_ok=True)
        if root is None or root.tag != f"{{{ATOM}}}feed":
            raise FetchError("This address is not an OPDS catalogue (no Atom feed)")
        return root

    def formats(self, entry: DiscoverEntry) -> list[str]:
        return ordered([f for f in entry_formats(entry) if f in SUPPORTED_FORMATS])

    def downloads(
        self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry, fmt: str
    ) -> list[Download]:
        url = entry_formats(entry).get(fmt)
        return [Download(url, fmt, self.provider(url))] if url else []

    def cover(self, http: PoliteClient, source: DiscoverSource, entry: DiscoverEntry) -> str | None:
        return entry.image_url or entry.cover_url

    def page_url(self, source_id: str) -> str | None:
        # An OPDS id is often a URN; the entry's own HTML page (``detail_url``) is used instead.
        return None


def new_source_name(url: str, taken: set[str]) -> str:
    base = f"opds-{slugify(urlsplit(url).hostname or 'catalogue')}"[:56]
    name, i = base, 2
    while name in taken:
        name = f"{base}-{i}"
        i += 1
    return name


def normalize_url(value: str) -> str:
    """The catalogue address as stored; raises ``ValueError`` with a user-facing message."""
    value = value.strip()
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Paste an http:// or https:// address")
    if parts.username or parts.password:
        raise ValueError("Catalogues that need a login are not supported yet")
    return value


# --- Parsing -------------------------------------------------------------------------------


def _entries(feed: etree._Element) -> list[etree._Element]:
    return feed.findall("a:entry", NS)


def _text(el: etree._Element | None) -> str | None:
    if el is None:
        return None
    text = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
    return text or None


def _first(entry: etree._Element, *paths: str) -> str | None:
    for path in paths:
        value = _text(entry.find(path, NS))
        if value:
            return value
    return None


def _link(feed: etree._Element, rel: str, base: str) -> str | None:
    for link in feed.findall("a:link", NS):
        if link.get("rel") == rel and link.get("href"):
            return urljoin(base, link.get("href"))
    return None


def _media(type_: str | None) -> str:
    return (type_ or "").split(";")[0].strip().lower()


def navigation_target(feed: etree._Element, base: str) -> tuple[str, str] | None:
    """The subsection of a navigation feed most likely to list every book: (url, title)."""
    best: tuple[int, str, str] | None = None
    for i, entry in enumerate(_entries(feed)):
        title = _first(entry, "a:title") or ""
        for link in entry.findall("a:link", NS):
            href, type_ = link.get("href"), link.get("type") or ""
            if not href or "atom+xml" not in type_ or href.startswith("data:"):
                continue
            score = 0
            if link.get("rel") == "http://opds-spec.org/sort/new":
                score += 4
            if _ALL_BOOKS.search(title):
                score += 2
            if "kind=acquisition" in type_.replace(" ", ""):
                score += 1
            # Earlier entries win ties; catalogues put the main list first.
            candidate = (score * 1000 - i, urljoin(base, href), title)
            if best is None or candidate[0] > best[0]:
                best = candidate
    return (best[1], best[2]) if best else None


def parse_entry(
    entry: etree._Element, base: str, default_license: str | None = None
) -> Entry | None:
    raw_id = _first(entry, "a:id")
    title = _first(entry, "a:title")
    if not raw_id or not title:
        return None
    formats: dict[str, str] = {}
    thumb = image = page = None
    rights = _first(entry, "dcterms:rights", "dc:rights", "a:rights")
    for link in entry.findall("a:link", NS):
        href, rel, type_ = link.get("href"), link.get("rel") or "", _media(link.get("type"))
        if not href or href.startswith("data:"):
            continue
        url = urljoin(base, href)
        if not url.startswith(("http://", "https://")):
            continue
        if rel in ACQUISITION:
            fmt = MEDIA_TYPES.get(type_)
            if fmt and fmt in SUPPORTED_FORMATS:
                formats.setdefault(fmt, url)
                rights = rights or link.get(f"{{{DC_TERMS}}}rights")
        elif rel in THUMBNAIL:
            thumb = thumb or url
        elif rel in IMAGE:
            image = image or url
        elif rel == "alternate" and type_ == "text/html":
            page = page or url
    if not formats:
        return None  # nothing free to download (buy/borrow only, or unsupported formats)

    authors = [person_name(_text(a.find("a:name", NS))) for a in entry.findall("a:author", NS)]
    names = list(dict.fromkeys(a for a in authors if a))[:4]
    year_text = _first(entry, "dcterms:issued", "dc:issued", "dc:date") or ""
    year = re.search(r"\b(1[0-9]{3}|20[0-9]{2}|2100)\b", year_text)
    isbn = None
    for el in entry.findall("dc:identifier", NS) + entry.findall("dcterms:identifier", NS):
        isbn = isbn13(_text(el))
        if isbn:
            break
    subjects = [c.get("label") or c.get("term") for c in entry.findall("a:category", NS)]
    source_id = raw_id if len(raw_id) <= 200 else hashlib.sha1(raw_id.encode()).hexdigest()
    return Entry(
        source_id=source_id,
        title=title[:1024],
        author=", ".join(names) or None,
        language=normalize_language(_first(entry, "dcterms:language", "dc:language")),
        year=int(year.group(1)) if year else None,
        isbn=isbn,
        subjects="; ".join(dict.fromkeys(s for s in subjects if s))[:4000] or None,
        license=(rights or default_license or None),
        cover_url=thumb or image,
        image_url=image or thumb,
        formats=formats,
        detail_url=page,
    )
