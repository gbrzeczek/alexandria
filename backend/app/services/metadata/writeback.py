"""EPUB metadata write-back (SPEC §3.4): title, author, language, description, publisher, ISBN,
date, series and cover go into ``book.epub``'s OPF, then the result goes through the sanitizer.

Only ``book.epub`` is ever rewritten; ``original.<ext>`` is never touched (AGENTS.md invariant 1).
Existing cover images are replaced in place, so cover pages that show them keep working; a book
without one gets ``alexandria-cover.jpg`` plus ``<meta name="cover">`` (which Kindle reads) and,
in EPUB 3, the ``cover-image`` property.

``book.epub`` belongs to the asset, metadata to each library's ``books`` row. The EPUB carries the
metadata of the book that was written back last (see SPEC §3.4, "Shared files").
"""

import io
import os
import posixpath
import threading
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

from lxml import etree
from PIL import Image

from app.services.metadata.fields import Metadata
from app.services.sanitizer import SanitizeReport, sanitize_epub

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NS = {"opf": OPF_NS, "dc": DC_NS, "c": "urn:oasis:names:tc:opendocument:xmlns:container"}
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
COVER_ID = "alexandria-cover"

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


@contextmanager
def asset_lock(asset_id: int):  # type: ignore[no-untyped-def]
    """Serializes read-modify-write of one asset's ``book.epub`` (write-back vs. conversion)."""
    with _locks_guard:
        lock = _locks.setdefault(asset_id, threading.Lock())
    with lock:
        yield


def _opf_path(zf: zipfile.ZipFile) -> str:
    names = zf.namelist()
    if "META-INF/container.xml" in names:
        root = etree.fromstring(zf.read("META-INF/container.xml"), _PARSER)
        el = root.find(".//c:rootfile", NS) if root is not None else None
        if el is not None and el.get("full-path") in names:
            return str(el.get("full-path"))
    found = next((n for n in names if n.lower().endswith(".opf")), None)
    if found is None:
        raise ValueError("EPUB has no package document")
    return found


def _image_as(cover_jpeg: bytes, media_type: str) -> tuple[bytes, str]:
    if media_type in ("image/jpeg", "image/jpg"):
        return cover_jpeg, "image/jpeg"
    if media_type == "image/png":
        out = io.BytesIO()
        Image.open(io.BytesIO(cover_jpeg)).save(out, "PNG", optimize=True)
        return out.getvalue(), "image/png"
    return cover_jpeg, "image/jpeg"


def _file_as(name: str) -> str:
    parts = name.split()
    return f"{parts[-1]}, {' '.join(parts[:-1])}" if len(parts) > 1 else name


def rewrite_opf(pkg: etree._Element, meta: Metadata, *, epub3: bool) -> etree._Element:
    """Update ``<metadata>`` in place; returns it."""
    md = pkg.find("opf:metadata", NS)
    if md is None:
        md = etree.Element(f"{{{OPF_NS}}}metadata", nsmap={"dc": DC_NS, "opf": OPF_NS})
        pkg.insert(0, md)

    def dcs(tag: str) -> list[etree._Element]:
        return list(md.iterfind(f"dc:{tag}", NS))

    def set_dc(tag: str, value: str | None, *, single: bool = True) -> None:
        if not value:
            return
        found = dcs(tag)
        if found:
            found[0].text = value
            for extra in found[1:] if single else []:
                md.remove(extra)
        else:
            el = etree.SubElement(md, f"{{{DC_NS}}}{tag}")
            el.text = value

    def metas(**attrs: str) -> list[etree._Element]:
        return [
            m
            for m in md.iter(f"{{{OPF_NS}}}meta", "meta")
            if all(m.get(k.replace("_", "-")) == v for k, v in attrs.items())
        ]

    def drop(elements: list[etree._Element]) -> None:
        for el in elements:
            if el.getparent() is not None:
                el.getparent().remove(el)

    set_dc("title", meta.title)

    if meta.author:
        refines_role = {
            (m.get("refines") or "").lstrip("#"): (m.text or "").strip()
            for m in metas(property="role")
        }
        old = [
            c
            for c in dcs("creator")
            if (c.get(f"{{{OPF_NS}}}role") or refines_role.get(c.get("id") or "") or "aut") == "aut"
        ]
        prev = old[0].getprevious() if old else None
        old_ids = {c.get("id") for c in old if c.get("id")}
        drop(
            [
                m
                for m in md.iter(f"{{{OPF_NS}}}meta")
                if (m.get("refines") or "").lstrip("#") in old_ids
            ]
        )
        drop(old)
        if not old:
            anchor = len(md)
        elif prev is not None and prev.getparent() is md:
            anchor = md.index(prev) + 1
        else:
            anchor = 0
        for i, name in enumerate(n.strip() for n in meta.author.split(",") if n.strip()):
            el = etree.Element(f"{{{DC_NS}}}creator")
            el.text = name
            if epub3:
                cid = f"alexandria-creator-{i + 1}"
                el.set("id", cid)
                md.insert(anchor, el)
                role = etree.Element(f"{{{OPF_NS}}}meta", refines=f"#{cid}", property="role")
                role.set("scheme", "marc:relators")
                role.text = "aut"
                file_as = etree.Element(f"{{{OPF_NS}}}meta", refines=f"#{cid}", property="file-as")
                file_as.text = _file_as(name)
                md.append(role)
                md.append(file_as)
            else:
                el.set(f"{{{OPF_NS}}}role", "aut")
                el.set(f"{{{OPF_NS}}}file-as", _file_as(name))
                md.insert(anchor, el)
            anchor += 1

    set_dc("language", meta.language)
    set_dc("description", meta.description)
    set_dc("publisher", meta.publisher)
    if meta.published_year:
        dates = dcs("date")
        if not dates or not (dates[0].text or "").strip().startswith(str(meta.published_year)):
            set_dc("date", str(meta.published_year))

    if meta.isbn and not any(
        meta.isbn in (el.text or "").replace("-", "") for el in dcs("identifier")
    ):
        el = etree.SubElement(md, f"{{{DC_NS}}}identifier")
        if epub3:
            el.text = f"urn:isbn:{meta.isbn}"
        else:
            el.set(f"{{{OPF_NS}}}scheme", "ISBN")
            el.text = meta.isbn

    if meta.series:
        drop(metas(name="calibre:series") + metas(name="calibre:series_index"))
        etree.SubElement(md, f"{{{OPF_NS}}}meta", name="calibre:series", content=meta.series)
        if meta.series_index is not None:
            index = f"{meta.series_index:g}"
            etree.SubElement(md, f"{{{OPF_NS}}}meta", name="calibre:series_index", content=index)
        if epub3:
            old = metas(property="belongs-to-collection")
            old_ids = {m.get("id") for m in old if m.get("id")}
            drop(
                [
                    m
                    for m in md.iter(f"{{{OPF_NS}}}meta")
                    if (m.get("refines") or "").lstrip("#") in old_ids
                ]
            )
            drop(old)
            coll = etree.SubElement(
                md, f"{{{OPF_NS}}}meta", property="belongs-to-collection", id="alexandria-series"
            )
            coll.text = meta.series
            kind = etree.SubElement(
                md, f"{{{OPF_NS}}}meta", refines="#alexandria-series", property="collection-type"
            )
            kind.text = "series"
            if meta.series_index is not None:
                pos = etree.SubElement(
                    md, f"{{{OPF_NS}}}meta", refines="#alexandria-series", property="group-position"
                )
                pos.text = f"{meta.series_index:g}"
    return md


def embed(src: Path, dst: Path, meta: Metadata, cover_jpeg: bytes | None) -> None:
    """Write a copy of ``src`` with updated OPF metadata (and cover) to ``dst``. Not sanitized."""
    with zipfile.ZipFile(src) as zf:
        opf_path = _opf_path(zf)
        opf_dir = posixpath.dirname(opf_path)
        pkg = etree.fromstring(zf.read(opf_path), _PARSER)
        if pkg is None:
            raise ValueError("The package document is unreadable")
        epub3 = (pkg.get("version") or "2.0").startswith("3")
        md = rewrite_opf(pkg, meta, epub3=epub3)

        replaced: dict[str, bytes] = {}
        if cover_jpeg:
            manifest = pkg.find("opf:manifest", NS)
            if manifest is None:
                manifest = etree.SubElement(pkg, f"{{{OPF_NS}}}manifest")
            items = {it.get("id"): it for it in manifest.iterfind("opf:item", NS)}
            cover_meta = next(
                (m for m in md.iter(f"{{{OPF_NS}}}meta", "meta") if m.get("name") == "cover"), None
            )
            item = items.get(cover_meta.get("content")) if cover_meta is not None else None
            if item is None:
                item = next(
                    (
                        it
                        for it in items.values()
                        if "cover-image" in (it.get("properties") or "").split()
                    ),
                    None,
                )
            if item is not None and (item.get("media-type") or "").startswith("image/"):
                data, media = _image_as(cover_jpeg, item.get("media-type") or "")
                item.set("media-type", media)
                path = posixpath.normpath(posixpath.join(opf_dir, unquote(item.get("href") or "")))
                replaced[path] = data
            else:
                href = "alexandria-cover.jpg"
                path = posixpath.join(opf_dir, href) if opf_dir else href
                item = etree.SubElement(manifest, f"{{{OPF_NS}}}item", id=COVER_ID, href=href)
                item.set("media-type", "image/jpeg")
                replaced[path] = cover_jpeg
            if epub3:
                for it in items.values():
                    props = (it.get("properties") or "").split()
                    if "cover-image" in props and it is not item:
                        rest = " ".join(p for p in props if p != "cover-image")
                        if rest:
                            it.set("properties", rest)
                        else:
                            del it.attrib["properties"]
                props = (item.get("properties") or "").split()
                if "cover-image" not in props:
                    item.set("properties", " ".join([*props, "cover-image"]))
            if cover_meta is None:
                cover_meta = etree.SubElement(md, f"{{{OPF_NS}}}meta", name="cover")
            cover_meta.set("content", item.get("id") or COVER_ID)

        opf_bytes = etree.tostring(pkg, xml_declaration=True, encoding="utf-8")
        tmp = dst.with_name(dst.name + ".part")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
            written = set()
            for info in zf.infolist():
                if info.is_dir() or info.filename in written:
                    continue
                if info.filename == opf_path:
                    data = opf_bytes
                elif info.filename in replaced:
                    data = replaced.pop(info.filename)
                else:
                    data = zf.read(info)
                kind = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
                out.writestr(info.filename, data, compress_type=kind)
                written.add(info.filename)
            for name, data in replaced.items():
                out.writestr(name, data)
        os.replace(tmp, dst)


def write_back(
    src: Path,
    dst: Path,
    meta: Metadata,
    cover_jpeg: bytes | None,
    *,
    identifier: str | None = None,
    log: Callable[[str], None] | None = None,
) -> SanitizeReport:
    """Embed metadata into a copy of ``src`` and sanitize it into ``dst`` (both new files)."""
    staged = dst.with_name(dst.stem + ".meta.epub")
    try:
        embed(src, staged, meta, cover_jpeg)
        return sanitize_epub(
            staged,
            dst,
            title=meta.title,
            author=meta.author,
            language=meta.language,
            identifier=identifier,
            log=log,
        )
    finally:
        staged.unlink(missing_ok=True)
