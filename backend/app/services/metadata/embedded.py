"""Metadata the file itself carries: EPUB OPF, MOBI/AZW3 EXTH, FB2 ``<description>``, PDF info.

Every reader is defensive: a damaged or unusual file yields an empty :class:`Embedded`, never an
exception, because extraction is a best-effort first step of enrichment.
"""

import base64
import logging
import posixpath
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import lxml.html
from lxml import etree

from app.services.metadata.fields import (
    Metadata,
    clean_text,
    find_isbns,
    isbn13,
    join_authors,
    normalize,
    parse_year,
)

logger = logging.getLogger("alexandria.metadata")

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NS = {"opf": OPF_NS, "dc": DC_NS, "c": "urn:oasis:names:tc:opendocument:xmlns:container"}
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=False)
SAMPLE_CHARS = 6000
MAX_MOBI_BYTES = 256 * 1024 * 1024


@dataclass
class Embedded:
    meta: Metadata = field(default_factory=Metadata)
    cover: bytes | None = None
    # True for a rendered first page (PDF): only a fallback until a real cover is found.
    cover_generated: bool = False
    text: str = ""

    def merged(self, other: "Embedded") -> "Embedded":
        cover, generated = self.cover, self.cover_generated
        if other.cover and (cover is None or (generated and not other.cover_generated)):
            cover, generated = other.cover, other.cover_generated
        return Embedded(
            meta=self.meta.merged(other.meta),
            cover=cover,
            cover_generated=generated,
            text=self.text or other.text,
        )


def extract(path: Path, fmt: str) -> Embedded:
    readers = {
        "epub": read_epub,
        "mobi": read_mobi,
        "azw3": read_mobi,
        "fb2": read_fb2,
        "pdf": read_pdf,
    }
    reader = readers.get(fmt)
    if reader is None or not path.exists():
        return Embedded()
    try:
        found = reader(path)
    except Exception:  # never let a broken file fail enrichment
        logger.warning("could not read metadata from %s", path.name, exc_info=True)
        return Embedded()
    found.meta = normalize(found.meta)
    return found


# --- EPUB ----------------------------------------------------------------------------------


def _text_of_markup(data: bytes) -> str:
    from app.services.sanitizer import decode_text

    text, _enc = decode_text(data)
    text = re.sub(r"^\s*<\?xml[^>]*>", "", text)
    try:
        root = lxml.html.fromstring(text) if text.strip() else None
    except (etree.ParserError, ValueError):
        return ""
    if root is None:
        return ""
    for bad in list(root.iter("script", "style", "head")):
        parent = bad.getparent()
        if parent is not None:
            parent.remove(bad)
    return re.sub(r"\s+", " ", " ".join(root.itertext())).strip()


def _opf_path(zf: zipfile.ZipFile) -> str | None:
    names = zf.namelist()
    if "META-INF/container.xml" in names:
        root = etree.fromstring(zf.read("META-INF/container.xml"), _PARSER)
        if root is not None:
            el = root.find(".//c:rootfile", NS)
            if el is not None and el.get("full-path") in names:
                return el.get("full-path")
    return next((n for n in names if n.lower().endswith(".opf")), None)


def read_epub(path: Path) -> Embedded:
    with zipfile.ZipFile(path) as zf:
        opf_path = _opf_path(zf)
        if opf_path is None:
            return Embedded()
        pkg = etree.fromstring(zf.read(opf_path), _PARSER)
        if pkg is None:
            return Embedded()
        opf_dir = posixpath.dirname(opf_path)
        names = set(zf.namelist())

        def zpath(href: str) -> str:
            return posixpath.normpath(posixpath.join(opf_dir, unquote(href.split("#", 1)[0])))

        meta_el = pkg.find("opf:metadata", NS)
        if meta_el is None:
            meta_el = pkg.find(".//{*}metadata")
        if meta_el is None:
            return Embedded()

        def texts(tag: str) -> list[etree._Element]:
            return [e for e in meta_el.iter(f"{{{DC_NS}}}{tag}") if (e.text or "").strip()]

        refines: dict[str, dict[str, str]] = {}
        named: dict[str, str] = {}
        for m in meta_el.iter(f"{{{OPF_NS}}}meta", "meta"):
            if m.get("refines") and m.get("property"):
                refines.setdefault(m.get("refines", "").lstrip("#"), {})[m.get("property", "")] = (
                    m.text or ""
                ).strip()
            elif m.get("name"):
                named[m.get("name", "")] = m.get("content") or ""

        creators = []
        for el in texts("creator"):
            role = el.get(f"{{{OPF_NS}}}role") or refines.get(el.get("id") or "", {}).get("role")
            if role in (None, "", "aut"):
                creators.append(el.text)

        isbn = None
        for el in texts("identifier"):
            scheme = (el.get(f"{{{OPF_NS}}}scheme") or "").lower()
            value = (el.text or "").strip()
            candidate = isbn13(value.removeprefix("urn:isbn:"))
            if candidate and (scheme == "isbn" or "isbn" in value.lower() or not isbn):
                isbn = candidate

        series = named.get("calibre:series") or None
        series_index = _float(named.get("calibre:series_index"))
        if not series:
            for m in meta_el.iter(f"{{{OPF_NS}}}meta", "meta"):
                if m.get("property") == "belongs-to-collection" and (m.text or "").strip():
                    series = m.text.strip()  # type: ignore[union-attr]
                    series_index = _float(refines.get(m.get("id") or "", {}).get("group-position"))
                    break

        first = lambda tag: (texts(tag)[0].text or "").strip() if texts(tag) else None  # noqa: E731
        meta = Metadata(
            title=first("title"),
            author=join_authors(creators),
            language=first("language"),
            isbn=isbn,
            description=first("description"),
            publisher=first("publisher"),
            published_year=parse_year(first("date")),
            series=series,
            series_index=series_index,
        )

        # Cover: <meta name="cover">, EPUB 3 cover-image, the guide, then a likely file name.
        items = {}
        for it in pkg.iterfind("opf:manifest/opf:item", NS):
            items[it.get("id")] = it
        cover_href: str | None = None
        cover_id = named.get("cover")
        if (
            cover_id
            and cover_id in items
            and (items[cover_id].get("media-type") or "").startswith("image/")
        ):
            cover_href = items[cover_id].get("href")
        if cover_href is None:
            for it in items.values():
                if "cover-image" in (it.get("properties") or "").split():
                    cover_href = it.get("href")
                    break
        if cover_href is None:
            ref = pkg.find("opf:guide/opf:reference[@type='cover']", NS)
            if ref is not None and ref.get("href"):
                href = ref.get("href", "")
                if re.search(r"\.(jpe?g|png|gif|webp)$", href, re.I):
                    cover_href = href
                elif zpath(href) in names:
                    page = zf.read(zpath(href))
                    m = re.search(
                        rb"""(?:src|xlink:href)\s*=\s*["']([^"']+\.(?:jpe?g|png|gif|webp))""",
                        page,
                        re.I,
                    )
                    if m:
                        inner = posixpath.normpath(
                            posixpath.join(
                                posixpath.dirname(zpath(href)), unquote(m.group(1).decode())
                            )
                        )
                        cover_href = posixpath.relpath(inner, opf_dir or ".")
        if cover_href is None:
            for it in items.values():
                if (it.get("media-type") or "").startswith("image/") and "cover" in (
                    (it.get("id") or "") + (it.get("href") or "")
                ).lower():
                    cover_href = it.get("href")
                    break
        cover = None
        if cover_href and zpath(cover_href) in names:
            cover = zf.read(zpath(cover_href))

        # Opening text for inference: the first spine documents with real content.
        chunks: list[str] = []
        total = 0
        for ref in pkg.iterfind("opf:spine/opf:itemref", NS):
            it = items.get(ref.get("idref"))
            if it is None or zpath(it.get("href") or "") not in names:
                continue
            text = _text_of_markup(zf.read(zpath(it.get("href") or "")))
            if len(text) < 40:
                continue
            chunks.append(text)
            total += len(text)
            if total >= SAMPLE_CHARS:
                break
    return Embedded(meta=meta, cover=cover, text="\n".join(chunks)[:SAMPLE_CHARS])


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None  # type: ignore[arg-type]
    except ValueError:
        return None


# --- MOBI / AZW3 ---------------------------------------------------------------------------

_EXTH_AUTHOR, _EXTH_PUBLISHER, _EXTH_DESCRIPTION, _EXTH_ISBN = 100, 101, 103, 104
_EXTH_DATE, _EXTH_COVER, _EXTH_THUMB, _EXTH_TITLE, _EXTH_LANGUAGE = 106, 201, 202, 503, 524
# Windows LCID primary language → ISO 639-1, for files without EXTH 524.
_LCID = {
    0x15: "pl",
    0x09: "en",
    0x07: "de",
    0x0C: "fr",
    0x19: "ru",
    0x0A: "es",
    0x10: "it",
    0x05: "cs",
}


def _palmdoc_decompress(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        c = data[i]
        i += 1
        if 1 <= c <= 8:
            out += data[i : i + c]
            i += c
        elif c < 0x80:
            out.append(c)
        elif c >= 0xC0:
            out += b" " + bytes([c ^ 0x80])
        elif i < len(data):
            pair = (c << 8) | data[i]
            i += 1
            dist, length = (pair >> 3) & 0x7FF, (pair & 7) + 3
            if dist == 0 or dist > len(out):
                break
            for _ in range(length):
                out.append(out[-dist])
    return bytes(out)


def read_mobi(path: Path) -> Embedded:
    data = path.read_bytes()[:MAX_MOBI_BYTES]
    if len(data) < 78 or data[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
        return Embedded()
    count = struct.unpack(">H", data[76:78])[0]
    offsets = [struct.unpack(">I", data[78 + 8 * i : 82 + 8 * i])[0] for i in range(count)]
    offsets.append(len(data))

    def record(i: int) -> bytes:
        return data[offsets[i] : offsets[i + 1]] if 0 <= i < count else b""

    rec0 = record(0)
    if len(rec0) < 24 or rec0[16:20] != b"MOBI":
        return Embedded()
    compression = struct.unpack(">H", rec0[0:2])[0]
    text_records = struct.unpack(">H", rec0[8:10])[0]
    header_len = struct.unpack(">I", rec0[20:24])[0]
    encoding = "utf-8" if struct.unpack(">I", rec0[28:32])[0] == 65001 else "cp1252"

    def u32(off: int) -> int:
        return struct.unpack(">I", rec0[off : off + 4])[0] if len(rec0) >= off + 4 else 0

    name_off, name_len = u32(84), u32(88)
    full_name = (
        rec0[name_off : name_off + name_len].decode(encoding, "replace") if name_len else None
    )
    locale = u32(92)
    first_image = u32(108)
    exth_flags = u32(128)

    exth: dict[int, list[bytes]] = {}
    if exth_flags & 0x40:
        start = 16 + header_len
        if rec0[start : start + 4] == b"EXTH":
            n = struct.unpack(">I", rec0[start + 8 : start + 12])[0]
            pos = start + 12
            for _ in range(n):
                if pos + 8 > len(rec0):
                    break
                kind, length = struct.unpack(">II", rec0[pos : pos + 8])
                if length < 8:
                    break
                exth.setdefault(kind, []).append(rec0[pos + 8 : pos + length])
                pos += length

    def s(kind: int) -> str | None:
        values = exth.get(kind)
        return values[0].decode(encoding, "replace").strip() if values else None

    language = s(_EXTH_LANGUAGE) or _LCID.get(locale & 0xFF)
    meta = Metadata(
        title=s(_EXTH_TITLE) or full_name,
        author=join_authors(v.decode(encoding, "replace") for v in exth.get(_EXTH_AUTHOR, [])),
        publisher=s(_EXTH_PUBLISHER),
        description=s(_EXTH_DESCRIPTION),
        isbn=s(_EXTH_ISBN),
        published_year=parse_year(s(_EXTH_DATE)),
        language=language,
    )

    cover = None
    if first_image and first_image != 0xFFFFFFFF:
        for kind in (_EXTH_COVER, _EXTH_THUMB):
            if exth.get(kind):
                index = struct.unpack(">I", exth[kind][0][:4].rjust(4, b"\0"))[0]
                img = record(first_image + index)
                if (
                    img[:3] == b"\xff\xd8\xff"
                    or img[:8] == b"\x89PNG\r\n\x1a\n"
                    or img[:3] == b"GIF"
                ):
                    cover = img
                    break

    text = ""
    if compression in (1, 2):
        raw = b"".join(record(i) for i in range(1, min(text_records, 6) + 1))
        if compression == 2:
            raw = b"".join(
                _palmdoc_decompress(record(i)) for i in range(1, min(text_records, 6) + 1)
            )
        text = _text_of_markup(raw.decode(encoding, "replace").encode("utf-8"))[:SAMPLE_CHARS]
    return Embedded(meta=meta, cover=cover, text=text)


# --- FB2 -----------------------------------------------------------------------------------


def read_fb2(path: Path) -> Embedded:
    root = etree.fromstring(path.read_bytes(), _PARSER)
    if root is None:
        return Embedded()

    def find(el: etree._Element | None, tag: str) -> etree._Element | None:
        return None if el is None else el.find(f"{{*}}{tag}")

    def text(el: etree._Element | None) -> str | None:
        return (
            re.sub(r"\s+", " ", "".join(el.itertext())).strip() or None if el is not None else None
        )

    desc = find(root, "description")
    info = find(desc, "title-info")
    pub = find(desc, "publish-info")
    authors = []
    for a in info.iterfind("{*}author") if info is not None else []:
        parts = [text(find(a, t)) for t in ("first-name", "middle-name", "last-name")]
        authors.append(" ".join(p for p in parts if p))
    seq = find(info, "sequence")
    annotation = find(info, "annotation")
    meta = Metadata(
        title=text(find(info, "book-title")),
        author=join_authors(authors),
        language=text(find(info, "lang")),
        description=etree.tostring(annotation, encoding="unicode")
        if annotation is not None
        else None,
        series=seq.get("name") if seq is not None else None,
        series_index=_float(seq.get("number")) if seq is not None else None,
        publisher=text(find(pub, "publisher")),
        published_year=parse_year(text(find(pub, "year"))),
        isbn=text(find(pub, "isbn")),
    )
    cover = None
    page = find(info, "coverpage")
    image = find(page, "image")
    if image is not None:
        ref = next((v for k, v in image.attrib.items() if k.endswith("href")), "").lstrip("#")
        for binary in root.iterfind("{*}binary"):
            if binary.get("id") == ref and binary.text:
                cover = base64.b64decode(binary.text)
                break
    body = find(root, "body")
    sample = (text(body) or "")[:SAMPLE_CHARS]
    if meta.description:
        meta.description = clean_text(meta.description)
    return Embedded(meta=meta, cover=cover, text=sample)


# --- PDF -----------------------------------------------------------------------------------


def read_pdf(path: Path) -> Embedded:
    import pymupdf

    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            return Embedded()
        info = doc.metadata or {}
        pages = [doc[i].get_text("text") for i in range(min(5, doc.page_count))]
        text = re.sub(r"[ \t]+", " ", "\n".join(pages)).strip()
        isbns = find_isbns(text)
        cover = None
        if doc.page_count:
            page = doc[0]
            zoom = min(2.0, 1000 / max(page.rect.height, 1))
            cover = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
        language = getattr(doc, "language", None)
    meta = Metadata(
        title=info.get("title") or None,
        author=join_authors(re.split(r"\s*[;&]\s*|\s+and\s+|\s+i\s+", info.get("author") or "")),
        isbn=isbns[0] if isbns else None,
        language=language if isinstance(language, str) else None,
        # No year: a PDF's creation date is when the file was made, not the book.
    )
    return Embedded(meta=meta, cover=cover, cover_generated=True, text=text[:SAMPLE_CHARS])
