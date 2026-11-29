"""EPUB UTF-8 & Kindle sanitizer (SPEC §3.3, §3.7; AGENTS.md invariant 3).

Every EPUB Alexandria produces passes through :func:`sanitize_epub`, which writes a new file and
never touches its input. It:

* decodes every XHTML/HTML, CSS, OPF and NCX file whatever its real encoding (UTF-8, UTF-16,
  Windows-1250, ISO-8859-2, Windows-1252), repairing UTF-8 that was mis-decoded once ("Å‚" → "ł"),
  and re-encodes it as UTF-8;
* makes each spine document well-formed XHTML that starts with
  ``<?xml version="1.0" encoding="utf-8"?>`` and has ``<meta charset="utf-8"/>`` first in its
  ``<head>``;
* validates ``META-INF/container.xml``, the OPF (metadata, manifest, spine) and the NCX/nav,
  dropping dangling references and generating a table of contents when there is none;
* writes ``mimetype`` first and uncompressed, as the OCF spec requires.

Polish diacritics (ą ć ę ł ń ó ś ź ż) must survive all of this unchanged.
"""

import contextlib
import html.entities
import posixpath
import re
import unicodedata
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote
from xml.sax.saxutils import escape

import lxml.html
from lxml import etree

XHTML_NS = "http://www.w3.org/1999/xhtml"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"
EPUB_NS = "http://www.idpf.org/2007/ops"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
NS = {"opf": OPF_NS, "dc": DC_NS, "ncx": NCX_NS, "c": CONTAINER_NS, "x": XHTML_NS}

XML_DECL = '<?xml version="1.0" encoding="utf-8"?>\n'
XHTML_TYPES = {"application/xhtml+xml", "text/html"}
HTML_EXTS = (".xhtml", ".html", ".htm", ".xht")
FONT_OBFUSCATION = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}

POLISH_LETTERS = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
_RECOVER = etree.XMLParser(
    resolve_entities=False, no_network=True, recover=True, remove_blank_text=False
)

Logger = Callable[[str], None]


class SanitizeError(Exception):
    """The EPUB cannot be repaired (not a zip, no package document, no readable content)."""


@dataclass
class SanitizeReport:
    documents: int = 0
    reencoded: dict[str, str] = field(default_factory=dict)
    mojibake_fixed: list[str] = field(default_factory=list)
    rebuilt_markup: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    generated_toc: str | None = None
    language: str | None = None
    title: str | None = None
    text_chars: int = 0

    def summary(self) -> str:
        parts = [f"{self.documents} documents"]
        if self.reencoded:
            encs = sorted(set(self.reencoded.values()))
            parts.append(f"re-encoded {len(self.reencoded)} from {', '.join(encs)}")
        if self.mojibake_fixed:
            parts.append(f"repaired mojibake in {len(self.mojibake_fixed)}")
        if self.rebuilt_markup:
            parts.append(f"rebuilt markup in {len(self.rebuilt_markup)}")
        if self.generated_toc:
            parts.append(f"generated {self.generated_toc}")
        if self.warnings:
            parts.append(f"{len(self.warnings)} warnings")
        return ", ".join(parts)


# --- Text decoding ---------------------------------------------------------------------------

_SINGLE_BYTE = ("cp1250", "iso-8859-2", "cp1252")
_ALIASES = {
    "utf8": "utf-8",
    "utf-8": "utf-8",
    "windows-1250": "cp1250",
    "cp1250": "cp1250",
    "x-cp1250": "cp1250",
    "iso-8859-2": "iso-8859-2",
    "iso8859-2": "iso-8859-2",
    "latin2": "iso-8859-2",
    "l2": "iso-8859-2",
    "windows-1252": "cp1252",
    "cp1252": "cp1252",
    "iso-8859-1": "cp1252",  # browsers treat latin-1 labels as windows-1252 too
    "latin1": "cp1252",
    "us-ascii": "utf-8",
    "ascii": "utf-8",
}
# Characters that appear when Polish text is decoded with the wrong single-byte code page.
_SUSPICIOUS = set("±¶¼¥¦¬¹³¿œŸˇĽľšŠťŤ¨´¸")
_C1 = re.compile("[\x80-\x9f]")

_DECL_RE = re.compile(rb"""^\s*<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9._:-]+)["']""", re.I)
_META_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.I)
_CSS_CHARSET_RE = re.compile(rb"""^\s*@charset\s+["']([A-Za-z0-9._:-]+)["']\s*;""", re.I)


def _normalize_encoding(name: str | None) -> str | None:
    if not name:
        return None
    return _ALIASES.get(name.strip().lower(), name.strip().lower())


def declared_encoding(data: bytes) -> str | None:
    head = data[:2048]
    for pattern in (_DECL_RE, _META_RE, _CSS_CHARSET_RE):
        if m := pattern.search(head):
            return _normalize_encoding(m.group(1).decode("ascii", "ignore"))
    return None


def _score(text: str) -> int:
    polish = sum(1 for c in text if c in POLISH_LETTERS)
    bad = sum(1 for c in text if c in _SUSPICIOUS) + 3 * len(_C1.findall(text))
    return 3 * polish - 4 * bad


def _best_single_byte(data: bytes, hint: str | None) -> tuple[str, str]:
    best: tuple[int, str, str] | None = None
    for enc in _SINGLE_BYTE:
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _score(text) + (2 if enc == hint else 0)
        if best is None or score > best[0]:
            best = (score, enc, text)
    if best is None:  # cp1252 leaves five bytes undefined; latin-1 never fails
        return data.decode("latin-1"), "iso-8859-1"
    return best[2], best[1]


def decode_text(data: bytes) -> tuple[str, str]:
    """Decode a text file of unknown encoding. Returns ``(text, encoding_used)``."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    declared = declared_encoding(data)
    if declared == "utf-16":
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            declared = None
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    if declared and declared not in _SINGLE_BYTE and declared != "utf-8":
        try:
            return data.decode(declared), declared
        except (UnicodeDecodeError, LookupError):
            pass
    return _best_single_byte(data, declared)


# UTF-8 bytes shown through cp1252/latin-1 ("Å‚" for "ł"). Map each char back to its byte.
_CP1252_TO_BYTE: dict[str, int] = {}
for _b in range(256):
    with contextlib.suppress(UnicodeDecodeError):
        _CP1252_TO_BYTE.setdefault(bytes([_b]).decode("cp1252"), _b)
for _b in range(256):
    _CP1252_TO_BYTE.setdefault(chr(_b), _b)

_LEAD = "".join(sorted(c for c, b in _CP1252_TO_BYTE.items() if 0xC2 <= b <= 0xF4))
_CONT = "".join(sorted(c for c, b in _CP1252_TO_BYTE.items() if 0x80 <= b <= 0xBF))
_MOJIBAKE_RE = re.compile(f"[{re.escape(_LEAD)}][{re.escape(_CONT)}]{{1,3}}")


def fix_mojibake(text: str) -> tuple[str, int]:
    """Repair UTF-8 that was decoded as cp1252/latin-1 once. Returns ``(text, fixes)``."""
    fixes = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal fixes
        raw = bytes(_CP1252_TO_BYTE[c] for c in m.group(0))
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            # Maybe only a prefix is a full sequence (lead + n continuation bytes).
            for n in range(len(raw) - 1, 1, -1):
                try:
                    decoded = raw[:n].decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if _plausible(decoded):
                    fixes += 1
                    return decoded + m.group(0)[n:]
            return m.group(0)
        if not _plausible(decoded):
            return m.group(0)
        fixes += 1
        return decoded

    return _MOJIBAKE_RE.sub(repl, text), fixes


def _plausible(s: str) -> bool:
    return len(s) == 1 and unicodedata.category(s)[0] in "LPS" and ord(s) > 0x7F


def guess_language(text: str) -> str:
    """``pl`` when the text has Polish letters at a plausible rate, else ``en``."""
    sample = text[:200_000]
    letters = sum(1 for c in sample if c.isalpha())
    if not letters:
        return "en"
    polish = sum(1 for c in sample if c in POLISH_LETTERS)
    return "pl" if polish / letters > 0.004 else "en"


# --- XHTML ---------------------------------------------------------------------------------

_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.I)
_DOCTYPE_RE = re.compile(r"<!DOCTYPE[^>\[]*(\[[^\]]*\])?\s*>", re.I)
_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


def _numeric_entities(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name in _XML_ENTITIES:
            return m.group(0)
        if (cp := html.entities.name2codepoint.get(name)) is not None:
            return f"&#{cp};"
        if (val := html.entities.html5.get(name + ";")) is not None:
            return "".join(f"&#{ord(c)};" for c in val)
        return f"&amp;{name};"

    return _ENTITY_RE.sub(repl, text)


def _x(tag: str) -> str:
    return f"{{{XHTML_NS}}}{tag}"


def _local(tag: object) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def _to_xhtml_namespace(root: etree._Element) -> etree._Element:
    """Return an ``<html>`` root whose elements all live in the XHTML default namespace."""
    for el in root.iter():
        if isinstance(el.tag, str) and etree.QName(el).namespace is None:
            el.tag = _x(el.tag)
    if root.nsmap.get(None) == XHTML_NS:
        return root
    nsmap = {k: v for k, v in root.nsmap.items() if k is not None and v != XHTML_NS}
    nsmap[None] = XHTML_NS
    if any(a.startswith(f"{{{EPUB_NS}}}") for el in root.iter() for a in el.attrib):
        nsmap.setdefault("epub", EPUB_NS)
    new = etree.Element(_x("html"), nsmap=nsmap)
    for k, v in root.attrib.items():
        new.set(k, v)
    new.text = root.text
    for child in list(root):
        new.append(child)
    etree.cleanup_namespaces(new)
    return new


def _parse_markup(text: str) -> tuple[etree._Element, bool]:
    """Parse (X)HTML text. Returns ``(root, rebuilt)``; rebuilt means it was not well-formed."""
    body = _DOCTYPE_RE.sub("", _XML_DECL_RE.sub("", text, count=1), count=1).lstrip()
    body = _numeric_entities(body)
    try:
        return etree.fromstring(body.encode("utf-8"), _PARSER), False
    except etree.XMLSyntaxError:
        pass
    doc = lxml.html.document_fromstring(body or "<html><body></body></html>")
    xml = etree.tostring(doc, encoding="unicode", method="xml")
    return etree.fromstring(_numeric_entities(xml).encode("utf-8"), _RECOVER), True


def normalize_xhtml(text: str, fallback_title: str = "") -> tuple[str, bool]:
    """Well-formed UTF-8 XHTML with the XML declaration and ``<meta charset="utf-8"/>``."""
    doctype_m = _DOCTYPE_RE.search(text[:4096])
    root, rebuilt = _parse_markup(text)
    if _local(root.tag) != "html":
        wrapper = etree.Element("html")
        body_el = etree.SubElement(wrapper, "body")
        body_el.append(root)
        root = wrapper
    root = _to_xhtml_namespace(root)

    head = root.find(_x("head"))
    if head is None:
        head = etree.Element(_x("head"))
        root.insert(0, head)
    elif root.index(head) != 0:
        root.remove(head)
        root.insert(0, head)
    if root.find(_x("body")) is None:
        etree.SubElement(root, _x("body"))

    for meta in head.findall(_x("meta")):
        equiv = (meta.get("http-equiv") or "").lower()
        if meta.get("charset") is not None or equiv == "content-type":
            head.remove(meta)
    charset = etree.Element(_x("meta"))
    charset.set("charset", "utf-8")
    charset.tail = head.text
    head.text = "\n"
    head.insert(0, charset)
    title_el = head.find(_x("title"))
    if title_el is None:
        title_el = etree.SubElement(head, _x("title"))
        title_el.text = fallback_title
        title_el.tail = "\n"

    doctype = "<!DOCTYPE html>"
    if doctype_m and not doctype_m.group(1):
        doctype = re.sub(r"\s+", " ", doctype_m.group(0))
    serialized = etree.tostring(root, encoding="unicode", method="xml")
    return f"{XML_DECL}{doctype}\n{serialized}\n", rebuilt


def text_of(xhtml: str) -> str:
    try:
        root = etree.fromstring(xhtml.encode("utf-8"), _RECOVER)
    except etree.XMLSyntaxError:
        return ""
    if root is None:
        return ""
    body = root.find(_x("body"))
    return " ".join((body if body is not None else root).itertext())


def _heading_of(xhtml: str) -> str | None:
    try:
        root = etree.fromstring(xhtml.encode("utf-8"), _RECOVER)
    except etree.XMLSyntaxError:
        return None
    if root is None:
        return None
    for tag in ("h1", "h2", "h3"):
        el = root.find(f".//{_x(tag)}")
        if el is not None and (t := " ".join("".join(el.itertext()).split())):
            return t[:200]
    title = root.find(f"{_x('head')}/{_x('title')}")
    if title is not None and title.text and title.text.strip():
        return title.text.strip()[:200]
    return None


def normalize_css(text: str) -> str:
    text = re.sub(r"""^\s*@charset\s+["'][^"']*["']\s*;\s*""", "", text, count=1, flags=re.I)
    return '@charset "utf-8";\n' + text


def _xml_bytes(root: etree._Element) -> bytes:
    return (XML_DECL + etree.tostring(root, encoding="unicode") + "\n").encode("utf-8")


def _parse_xml_text(data: bytes, what: str) -> etree._Element:
    text, _ = decode_text(data)
    text, _ = fix_mojibake(text)
    body = _numeric_entities(_XML_DECL_RE.sub("", text, count=1).lstrip())
    try:
        return etree.fromstring(body.encode("utf-8"), _PARSER)
    except etree.XMLSyntaxError:
        root = etree.fromstring(body.encode("utf-8"), _RECOVER)
        if root is None:
            raise SanitizeError(f"{what} is not valid XML") from None
        return root


# --- Package -------------------------------------------------------------------------------


@dataclass
class _Item:
    id: str
    href: str  # as written in the OPF
    path: str  # zip path
    media_type: str
    properties: str
    el: etree._Element


def _zip_path(opf_dir: str, href: str) -> str:
    href = unquote(href.split("#", 1)[0])
    return (
        posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
    )


def _rel_href(from_dir: str, to_path: str) -> str:
    rel = posixpath.relpath(to_path, from_dir or ".")
    return quote(rel, safe="/#")


def _find_opf(names: list[str], zf: zipfile.ZipFile) -> str:
    if "META-INF/container.xml" in names:
        try:
            container = _parse_xml_text(zf.read("META-INF/container.xml"), "container.xml")
            for rf in container.iterfind(".//c:rootfile", NS):
                path = rf.get("full-path")
                if path and path in names:
                    return path
        except SanitizeError:
            pass
    candidates = sorted(n for n in names if n.lower().endswith(".opf"))
    if not candidates:
        raise SanitizeError("Not an EPUB: no package document (.opf) found")
    return candidates[0]


def _container_xml(opf_path: str) -> bytes:
    return (
        f'{XML_DECL}<container version="1.0" xmlns="{CONTAINER_NS}">\n'
        f"  <rootfiles>\n"
        f'    <rootfile full-path="{escape(opf_path)}"'
        ' media-type="application/oebps-package+xml"/>\n'
        f"  </rootfiles>\n</container>\n"
    ).encode()


def _check_drm(zf: zipfile.ZipFile, names: list[str]) -> None:
    if "META-INF/encryption.xml" not in names:
        return
    root = _parse_xml_text(zf.read("META-INF/encryption.xml"), "encryption.xml")
    for method in root.iter("{http://www.w3.org/2001/04/xmlenc#}EncryptionMethod"):
        if method.get("Algorithm") not in FONT_OBFUSCATION:
            raise SanitizeError("This EPUB is DRM-protected; Alexandria cannot convert it")
    if "META-INF/rights.xml" in names:
        raise SanitizeError("This EPUB is DRM-protected; Alexandria cannot convert it")


def _ensure_metadata(
    pkg: etree._Element,
    report: SanitizeReport,
    *,
    title: str | None,
    author: str | None,
    language: str | None,
    identifier: str | None,
) -> etree._Element:
    meta = pkg.find("opf:metadata", NS)
    if meta is None:
        meta = etree.Element(f"{{{OPF_NS}}}metadata", nsmap={"dc": DC_NS, "opf": OPF_NS})
        pkg.insert(0, meta)

    def dc(tag: str) -> etree._Element | None:
        for el in meta.iterfind(f"dc:{tag}", NS):
            if (el.text or "").strip():
                return el
        return None

    def add_dc(tag: str, value: str) -> etree._Element:
        el = etree.SubElement(meta, f"{{{DC_NS}}}{tag}")
        el.text = value
        return el

    existing_title = dc("title")
    if existing_title is None:
        add_dc("title", title or "Untitled")
        report.warnings.append("OPF had no title; added one")
    report.title = (dc("title").text or "").strip()  # type: ignore[union-attr]

    uid_name = pkg.get("unique-identifier")
    uid_el = None
    if uid_name:
        uid_el = next(
            (el for el in meta.iterfind("dc:identifier", NS) if el.get("id") == uid_name), None
        )
    if uid_el is None or not (uid_el.text or "").strip():
        uid_el = dc("identifier")
        if uid_el is None:
            uid_el = add_dc("identifier", f"urn:alexandria:{identifier or 'book'}")
            report.warnings.append("OPF had no identifier; added one")
        uid_el.set("id", uid_el.get("id") or "bookid")
        pkg.set("unique-identifier", uid_el.get("id"))  # type: ignore[arg-type]

    if dc("creator") is None and author:
        add_dc("creator", author)

    lang_el = dc("language")
    if lang_el is None:
        add_dc("language", language or "en")
        report.warnings.append(f"OPF had no language; set {language or 'en'}")
        report.language = language or "en"
    else:
        report.language = (lang_el.text or "").strip()
    return meta


def _ncx(title: str, uid: str, entries: list[tuple[str, str]]) -> bytes:
    points = "".join(
        f'    <navPoint id="np{i}" playOrder="{i}">\n'
        f"      <navLabel><text>{escape(label)}</text></navLabel>\n"
        f'      <content src="{escape(src)}"/>\n'
        f"    </navPoint>\n"
        for i, (label, src) in enumerate(entries, 1)
    )
    return (
        f'{XML_DECL}<ncx xmlns="{NCX_NS}" version="2005-1">\n'
        f'  <head><meta name="dtb:uid" content="{escape(uid)}"/></head>\n'
        f"  <docTitle><text>{escape(title)}</text></docTitle>\n"
        f"  <navMap>\n{points}  </navMap>\n</ncx>\n"
    ).encode()


def _nav(title: str, lang: str, entries: list[tuple[str, str]]) -> bytes:
    items = "".join(
        f'      <li><a href="{escape(src)}">{escape(label)}</a></li>\n' for label, src in entries
    )
    return (
        f"{XML_DECL}<!DOCTYPE html>\n"
        f'<html xmlns="{XHTML_NS}" xmlns:epub="{EPUB_NS}" lang="{escape(lang)}" '
        f'xml:lang="{escape(lang)}">\n'
        f'<head>\n<meta charset="utf-8"/>\n<title>{escape(title)}</title>\n</head>\n'
        f'<body>\n  <nav epub:type="toc" id="toc">\n    <h1>{escape(title)}</h1>\n'
        f"    <ol>\n{items}    </ol>\n  </nav>\n</body>\n</html>\n"
    ).encode()


def _unique_path(base_dir: str, name: str, taken: set[str]) -> str:
    stem, ext = posixpath.splitext(name)
    candidate, n = posixpath.join(base_dir, name) if base_dir else name, 1
    while candidate in taken:
        n += 1
        fname = f"{stem}-{n}{ext}"
        candidate = posixpath.join(base_dir, fname) if base_dir else fname
    return candidate


def sanitize_epub(
    src: Path,
    dst: Path,
    *,
    title: str | None = None,
    author: str | None = None,
    language: str | None = None,
    identifier: str | None = None,
    log: Logger | None = None,
) -> SanitizeReport:
    """Write a repaired, UTF-8-only copy of ``src`` to ``dst``. ``src`` is only read."""
    if src.resolve() == dst.resolve():
        raise ValueError("sanitize_epub never writes over its input")
    say = log or (lambda _m: None)
    report = SanitizeReport()
    try:
        zf = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SanitizeError("Not an EPUB: the file is not a valid ZIP archive") from exc

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        names = [i.filename for i in infos]
        _check_drm(zf, names)
        opf_path = _find_opf(names, zf)
        opf_dir = posixpath.dirname(opf_path)
        try:
            pkg = _parse_xml_text(zf.read(opf_path), "Package document")
        except (SanitizeError, etree.XMLSyntaxError) as exc:
            raise SanitizeError("The package document (.opf) is unreadable") from exc
        if _local(pkg.tag) != "package":
            raise SanitizeError("The package document (.opf) has no <package> root")
        version = pkg.get("version") or "2.0"
        epub3 = version.startswith("3")

        out: dict[str, bytes] = {}
        manifest = pkg.find("opf:manifest", NS)
        spine = pkg.find("opf:spine", NS)
        if manifest is None or spine is None:
            raise SanitizeError("The package document has no manifest or spine")

        # Manifest: drop items whose files are missing, fix HTML media types.
        items: dict[str, _Item] = {}
        name_set = set(names)
        lower_names = {n.lower(): n for n in names}
        for el in list(manifest.iterfind("opf:item", NS)):
            item_id, href = el.get("id"), el.get("href")
            if not item_id or not href:
                manifest.remove(el)
                continue
            path = _zip_path(opf_dir, href)
            if path not in name_set and path.lower() in lower_names:
                path = lower_names[path.lower()]
                el.set("href", _rel_href(opf_dir, path))
            if path not in name_set:
                manifest.remove(el)
                report.warnings.append(f"Manifest item {href} is missing; removed")
                continue
            media = (el.get("media-type") or "").strip().lower()
            if path.lower().endswith(HTML_EXTS) and media in ("", "text/html", "application/xml"):
                media = "application/xhtml+xml"
                el.set("media-type", media)
            items[item_id] = _Item(item_id, href, path, media, el.get("properties") or "", el)

        # Spine: drop dangling references and non-document entries.
        spine_items: list[_Item] = []
        for ref in list(spine.iterfind("opf:itemref", NS)):
            item = items.get(ref.get("idref") or "")
            if item is None or item.media_type not in XHTML_TYPES | {"application/xhtml+xml"}:
                spine.remove(ref)
                report.warnings.append(f"Spine entry {ref.get('idref')} is missing; removed")
                continue
            spine_items.append(item)
        if not spine_items:
            raise SanitizeError("The EPUB has no readable content (empty spine)")

        # Text resources: XHTML documents (all, not only the spine) and CSS.
        all_text: list[str] = []
        for item in items.values():
            raw = zf.read(item.path)
            if item.media_type in XHTML_TYPES:
                text, enc = decode_text(raw)
                text, fixed = fix_mojibake(text)
                if enc not in ("utf-8", "utf-8-sig") or declared_encoding(raw) not in (
                    None,
                    "utf-8",
                ):
                    report.reencoded[item.path] = enc
                if fixed:
                    report.mojibake_fixed.append(item.path)
                fallback = posixpath.splitext(posixpath.basename(item.path))[0]
                xhtml, rebuilt = normalize_xhtml(text, fallback_title=fallback)
                if rebuilt:
                    report.rebuilt_markup.append(item.path)
                out[item.path] = xhtml.encode("utf-8")
                if item in spine_items:
                    report.documents += 1
                    all_text.append(text_of(xhtml))
            elif item.media_type == "text/css":
                text, enc = decode_text(raw)
                text, _ = fix_mojibake(text)
                if enc not in ("utf-8", "utf-8-sig"):
                    report.reencoded[item.path] = enc
                out[item.path] = normalize_css(text).encode("utf-8")

        body_text = "\n".join(all_text)
        report.text_chars = len("".join(body_text.split()))
        detected = language or guess_language(body_text)
        meta = _ensure_metadata(
            pkg,
            report,
            title=title,
            author=author,
            language=detected,
            identifier=identifier,
        )
        uid = next(
            (
                (el.text or "").strip()
                for el in meta.iterfind("dc:identifier", NS)
                if el.get("id") == pkg.get("unique-identifier")
            ),
            "",
        )
        book_title = report.title or title or "Untitled"
        taken = set(names) | set(out)

        def toc_entries(rel_dir: str) -> list[tuple[str, str]]:
            entries = []
            for n, item in enumerate(spine_items, 1):
                label = _heading_of(out[item.path].decode("utf-8")) or f"Chapter {n}"
                entries.append((label, _rel_href(rel_dir, item.path)))
            return entries

        # NCX: validate or (for EPUB 2) generate.
        ncx_item = items.get(spine.get("toc") or "") or next(
            (i for i in items.values() if i.media_type == "application/x-dtbncx+xml"), None
        )
        if ncx_item is not None:
            try:
                ncx_root = _parse_xml_text(zf.read(ncx_item.path), "NCX")
                if _local(ncx_root.tag) != "ncx" or ncx_root.find("ncx:navMap", NS) is None:
                    raise SanitizeError("bad ncx")
                out[ncx_item.path] = _xml_bytes(ncx_root)
                spine.set("toc", ncx_item.id)
            except SanitizeError:
                ncx_dir = posixpath.dirname(ncx_item.path)
                out[ncx_item.path] = _ncx(book_title, uid, toc_entries(ncx_dir))
                report.warnings.append("NCX was unreadable; regenerated it")
                report.generated_toc = "NCX"
        elif spine.get("toc"):
            del spine.attrib["toc"]
        if ncx_item is None and not epub3:
            path = _unique_path(opf_dir, "toc.ncx", taken)
            out[path] = _ncx(book_title, uid, toc_entries(posixpath.dirname(path)))
            el = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
            el.set("id", "alexandria-ncx")
            el.set("href", _rel_href(opf_dir, path))
            el.set("media-type", "application/x-dtbncx+xml")
            spine.set("toc", "alexandria-ncx")
            report.generated_toc = "NCX"

        # Navigation document (EPUB 3).
        if epub3:
            nav_item = next((i for i in items.values() if "nav" in i.properties.split()), None)
            if nav_item is None or nav_item.path not in out:
                path = _unique_path(opf_dir, "nav.xhtml", taken)
                lang = report.language or detected
                out[path] = _nav(book_title, lang, toc_entries(posixpath.dirname(path)))
                el = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
                el.set("id", "alexandria-nav")
                el.set("href", _rel_href(opf_dir, path))
                el.set("media-type", "application/xhtml+xml")
                el.set("properties", "nav")
                report.generated_toc = "navigation document"

        out[opf_path] = _xml_bytes(pkg)
        out["META-INF/container.xml"] = _container_xml(opf_path)

        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        with zipfile.ZipFile(tmp, "w") as z:
            z.writestr(
                zipfile.ZipInfo("mimetype"),
                b"application/epub+zip",
                compress_type=zipfile.ZIP_STORED,
            )
            written = {"mimetype"}
            for info in infos:
                name = info.filename
                if name in written or name == "META-INF/rights.xml":
                    continue
                data = out.pop(name, None)
                if data is None:
                    data = zf.read(info)
                z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
                written.add(name)
            for name, data in out.items():
                if name not in written:
                    z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
        tmp.replace(dst)

    say(f"sanitized: {report.summary()}")
    for w in report.warnings[:20]:
        say(f"warning: {w}")
    return report


def verify_epub(path: Path) -> list[str]:
    """Problems that would make Kindle reject or garble the file (empty list = fine)."""
    problems: list[str] = []
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if (
            not infos
            or infos[0].filename != "mimetype"
            or infos[0].compress_type != zipfile.ZIP_STORED
        ):
            problems.append("mimetype is not the first, uncompressed entry")
        names = [i.filename for i in infos]
        opf_path = _find_opf(names, zf)
        pkg = etree.fromstring(zf.read(opf_path), _PARSER)
        opf_dir = posixpath.dirname(opf_path)
        items = {el.get("id"): el for el in pkg.iterfind("opf:manifest/opf:item", NS)}
        for ref in pkg.iterfind("opf:spine/opf:itemref", NS):
            el = items.get(ref.get("idref"))
            if el is None:
                problems.append(f"spine references missing item {ref.get('idref')}")
                continue
            data = zf.read(_zip_path(opf_dir, el.get("href") or ""))
            if not data.startswith(XML_DECL.strip().encode()):
                problems.append(f"{el.get('href')} lacks the UTF-8 XML declaration")
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                problems.append(f"{el.get('href')} is not valid UTF-8")
            if b'<meta charset="utf-8"/>' not in data:
                problems.append(f'{el.get("href")} lacks <meta charset="utf-8"/>')
    return problems
