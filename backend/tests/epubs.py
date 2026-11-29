"""Helpers that build small EPUB files for tests."""

import zipfile
from pathlib import Path

PANGRAM = "Zażółć gęślą jaźń. Pchnąć w tę łódź jeża lub ośm skrzyń fig. ĄĆĘŁŃÓŚŹŻ"

CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
    '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)


def opf(
    items: list[tuple[str, str, str]],
    spine: list[str],
    *,
    version: str = "2.0",
    toc: str | None = None,
    title: str | None = "Księga",
    language: str | None = None,
) -> str:
    manifest = "".join(f'<item id="{i}" href="{h}" media-type="{m}"/>' for i, h, m in items)
    refs = "".join(f'<itemref idref="{i}"/>' for i in spine)
    meta = '<dc:identifier id="uid">urn:test:1</dc:identifier>'
    if title:
        meta += f"<dc:title>{title}</dc:title>"
    if language:
        meta += f"<dc:language>{language}</dc:language>"
    toc_attr = f' toc="{toc}"' if toc else ""
    return (
        f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" '
        f'version="{version}" unique-identifier="uid"><metadata '
        f'xmlns:dc="http://purl.org/dc/elements/1.1/">{meta}</metadata>'
        f"<manifest>{manifest}</manifest><spine{toc_attr}>{refs}</spine></package>"
    )


def xhtml(body: str, *, head: str = "<title>t</title>", decl: str | None = None) -> str:
    prefix = f'<?xml version="1.0" encoding="{decl}"?>\n' if decl else ""
    return (
        f'{prefix}<html xmlns="http://www.w3.org/1999/xhtml"><head>{head}</head>'
        f"<body>{body}</body></html>"
    )


def make_epub(
    path: Path,
    docs: dict[str, bytes | str],
    *,
    opf_text: str | None = None,
    extra: dict[str, bytes | str] | None = None,
    mimetype: bool = True,
    **opf_kwargs: object,
) -> Path:
    """``docs`` maps file names under OEBPS/ to content; all go into manifest and spine."""
    if opf_text is None:
        items = [(f"d{i}", name, "application/xhtml+xml") for i, name in enumerate(docs)]
        opf_text = opf(items, [i for i, _, _ in items], **opf_kwargs)  # type: ignore[arg-type]
    with zipfile.ZipFile(path, "w") as z:
        if mimetype:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf_text)
        for name, data in docs.items():
            z.writestr(f"OEBPS/{name}", data)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return path


def read(path: Path, name: str) -> bytes:
    with zipfile.ZipFile(path) as z:
        return z.read(name)
