"""Builders for MOBI, FB2, PDF and image fixtures (EPUBs: ``tests.epubs``)."""

import base64
import io
import struct
from pathlib import Path

from PIL import Image


def image_bytes(
    size: tuple[int, int] = (300, 450),
    color: tuple[int, int, int] = (91, 35, 51),
    fmt: str = "JPEG",
) -> bytes:
    img = Image.new("RGB", size, color)
    # A lighter block so the image is not one flat colour.
    img.paste((233, 196, 106), (size[0] // 4, size[1] // 4, size[0] // 2, size[1] // 2))
    out = io.BytesIO()
    img.save(out, fmt)
    return out.getvalue()


def make_mobi(
    path: Path,
    *,
    title: str,
    exth: dict[int, list[str] | bytes],
    text: str = "<html><body><p>Treść książki.</p></body></html>",
    cover: bytes | None = None,
    locale: int = 0x15,
) -> Path:
    """A minimal uncompressed BOOKMOBI with an EXTH block and optional cover image record."""
    body = text.encode("utf-8")
    records: list[bytes] = []
    exth_items = []
    for kind, values in exth.items():
        for value in values if isinstance(values, list) else [values]:
            data = value.encode("utf-8") if isinstance(value, str) else value
            exth_items.append(struct.pack(">II", kind, len(data) + 8) + data)
    if cover is not None:
        exth_items.append(struct.pack(">III", 201, 12, 0))
    exth_data = b"".join(exth_items)
    exth_block = b"EXTH" + struct.pack(">II", 12 + len(exth_data), len(exth_items)) + exth_data
    exth_block += b"\0" * (-len(exth_block) % 4)

    header_len = 232
    name = title.encode("utf-8")
    first_image = 2 if cover is not None else 0xFFFFFFFF
    mobi = bytearray(header_len)
    mobi[0:4] = b"MOBI"
    struct.pack_into(">I", mobi, 4, header_len)
    struct.pack_into(">I", mobi, 8, 2)  # book
    struct.pack_into(">I", mobi, 12, 65001)  # UTF-8
    name_offset = 16 + header_len + len(exth_block)
    struct.pack_into(">I", mobi, 84 - 16, name_offset)
    struct.pack_into(">I", mobi, 88 - 16, len(name))
    struct.pack_into(">I", mobi, 92 - 16, locale)
    struct.pack_into(">I", mobi, 108 - 16, first_image)
    struct.pack_into(">I", mobi, 128 - 16, 0x40)
    palmdoc = struct.pack(">HHIHHHH", 1, 0, len(body), 1, 4096, 0, 0)
    rec0 = palmdoc + bytes(mobi) + exth_block + name + b"\0\0"
    records = [rec0, body]
    if cover is not None:
        records.append(cover)

    header = bytearray(78)
    header[0 : len(b"book")] = b"book"
    header[60:68] = b"BOOKMOBI"
    struct.pack_into(">H", header, 76, len(records))
    offset = 78 + 8 * len(records) + 2
    table = b""
    for i, rec in enumerate(records):
        table += struct.pack(">II", offset, i)
        offset += len(rec)
    path.write_bytes(bytes(header) + table + b"\0\0" + b"".join(records))
    return path


def make_fb2(path: Path, cover: bytes | None = None) -> Path:
    binary = ""
    coverpage = ""
    if cover is not None:
        coverpage = '<coverpage><image l:href="#cover.jpg"/></coverpage>'
        binary = (
            f'<binary id="cover.jpg" content-type="image/jpeg">'
            f"{base64.b64encode(cover).decode()}</binary>"
        )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
<description><title-info>
<author><first-name>Andrzej</first-name><last-name>Sapkowski</last-name></author>
<book-title>Krew elfów</book-title>
<annotation><p>Ciri trafia do świątyni Melitele.</p><p>Druga część sagi.</p></annotation>
<lang>pl</lang>
<sequence name="Wiedźmin" number="3"/>
{coverpage}
</title-info>
<publish-info><publisher>SuperNowa</publisher><year>1994</year><isbn>83-7054-061-9</isbn></publish-info>
</description>
<body><section><p>Mury Cintry płonęły.</p></section></body>
{binary}
</FictionBook>"""
    path.write_text(xml, encoding="utf-8")
    return path


def make_pdf(path: Path, *, title: str | None, author: str | None, text: str) -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontname="helv")
    meta = {}
    if title:
        meta["title"] = title
    if author:
        meta["author"] = author
    doc.set_metadata(meta)
    doc.save(path)
    doc.close()
    return path
