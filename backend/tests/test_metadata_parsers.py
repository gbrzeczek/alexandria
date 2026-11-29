"""Embedded metadata readers (EPUB, MOBI/AZW3, FB2, PDF), filename cleanup and field helpers."""

from pathlib import Path

import pytest

from app.services.metadata import embedded
from app.services.metadata.fields import (
    Metadata,
    apply_auto,
    apply_chosen,
    find_isbns,
    isbn13,
    normalize_language,
    person_name,
    read_sources,
)
from app.services.metadata.filename import parse_filename
from tests.books import image_bytes, make_fb2, make_mobi, make_pdf
from tests.epubs import make_epub, xhtml

# --- Filenames -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "title", "author", "series", "index", "year"),
    [
        ("Prus, Bolesław - Lalka (1890).mobi", "Lalka", "Bolesław Prus", None, None, 1890),
        (
            "Sapkowski Andrzej - Wiedźmin 01 - Ostatnie życzenie [retail].epub",
            "Ostatnie życzenie",
            "Andrzej Sapkowski",
            "Wiedźmin",
            1.0,
            None,
        ),
        (
            "Krew elfów (Wiedźmin, tom 3) - Andrzej Sapkowski www.ebook.pl.azw3",
            "Krew elfów",
            "Andrzej Sapkowski",
            "Wiedźmin",
            3.0,
            None,
        ),
        (
            "Olga_Tokarczuk_-_Bieguni_(ebook_PL).epub.zip",
            "Bieguni",
            "Olga Tokarczuk",
            None,
            None,
            None,
        ),
        ("lalka_-_boleslaw_prus.epub", "Lalka", "Boleslaw Prus", None, None, None),
        ("ZBRODNIA I KARA.pdf", "Zbrodnia i kara", None, None, None, None),
        ("LEM STANISŁAW - SOLARIS.epub", "Solaris", "Stanisław Lem", None, None, None),
        ("The Hobbit by J. R. R. Tolkien.epub", "The Hobbit", "J. R. R. Tolkien", None, None, None),
        ("Stanisław Lem – Solaris [v1.0].fb2", "Solaris", "Stanisław Lem", None, None, None),
        (
            "Herling-Grudziński - Inny świat.txt",
            "Inny świat",
            "Herling-Grudziński",
            None,
            None,
            None,
        ),
        ("Pan Tadeusz.epub", "Pan Tadeusz", None, None, None, None),
        ("Żółta_łódź_[scan]_[OCR].pdf", "Żółta łódź", None, None, None, None),
    ],
)
def test_parse_filename(
    name: str,
    title: str,
    author: str | None,
    series: str | None,
    index: float | None,
    year: int | None,
) -> None:
    g = parse_filename(name)
    assert (g.title, g.author, g.series, g.series_index, g.year) == (
        title,
        author,
        series,
        index,
        year,
    )


# --- Field helpers ---------------------------------------------------------------------------


def test_isbn_normalisation_and_search() -> None:
    assert isbn13("83-7054-061-9") == "9788370540616"
    assert isbn13("978-83-7327-189-0") == "9788373271890"
    assert isbn13("978-83-7327-189-1") is None  # bad check digit
    assert isbn13("12345") is None
    text = "Wydanie I. ISBN 978-83-08-04945-7\nNr 83-7054-061-9 (tom 3)"
    assert find_isbns(text) == ["9788308049457", "9788370540616"]


def test_names_and_languages() -> None:
    assert person_name("Prus, Bolesław (1847-1912)") == "Bolesław Prus"
    assert person_name("SIENKIEWICZ, HENRYK") == "Henryk Sienkiewicz"
    assert person_name("Szymborska, Wisława (1923-2012). Tłum.") is not None
    assert normalize_language("polski") == "pl"
    assert normalize_language("pl-PL") == "pl"
    assert normalize_language("eng") == "en"
    assert normalize_language("und") is None


class _Asset:
    original_filename = "Lalka.epub"


class _Book:
    def __init__(self, **values: object) -> None:
        self.asset = _Asset()
        self.metadata_sources = "{}"
        for name in ("title", "author", "series", "series_index", "language", "isbn"):
            setattr(self, name, None)
        for name in ("published_year", "publisher", "description"):
            setattr(self, name, None)
        for k, v in values.items():
            setattr(self, k, v)


def test_source_ranks_protect_operator_edits() -> None:
    book = _Book(title="Lalka", author="Prus")
    book.metadata_sources = '{"title": "filename", "author": "user"}'
    changed = apply_auto(
        book,
        Metadata(title="Lalka. Tom 1", author="Bolesław Prus", isbn="9788373271890"),
        "embedded",
    )
    assert set(changed) == {"title", "isbn"}
    assert book.author == "Prus"  # typed by the operator
    sources = read_sources(book.metadata_sources)
    assert sources["title"] == "embedded" and sources["author"] == "user"
    # A provider ranks below what the file says: fills gaps only.
    assert apply_auto(book, Metadata(title="Lalka (wyd. 2)", publisher="PIW"), "provider:bn") == [
        "publisher"
    ]
    # The operator's explicit choice overwrites anything.
    assert apply_chosen(book, {"author": "Bolesław Prus"}, "bn") == ["author"]
    assert read_sources(book.metadata_sources)["author"] == "applied:bn"


# --- EPUB --------------------------------------------------------------------------------------

DOC = xhtml("<h1>Rozdział pierwszy</h1><p>" + "Zażółć gęślą jaźń. " * 10 + "</p>")


def test_epub2_opf_with_calibre_series_and_cover(tmp_path: Path) -> None:
    cover = image_bytes()
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
<dc:identifier id="uid">urn:uuid:1</dc:identifier>
<dc:identifier opf:scheme="ISBN">978-83-7327-189-0</dc:identifier>
<dc:title>W pustyni i w puszczy</dc:title>
<dc:creator opf:role="aut">Sienkiewicz, Henryk</dc:creator>
<dc:creator opf:role="ill">Ilustrator</dc:creator>
<dc:language>pl</dc:language>
<dc:publisher>Greg</dc:publisher>
<dc:date>2010-05-01</dc:date>
<dc:description>&lt;p&gt;Staś i Nel w Afryce.&lt;/p&gt;</dc:description>
<meta name="calibre:series" content="Lektury"/>
<meta name="calibre:series_index" content="4"/>
<meta name="cover" content="img"/>
</metadata>
<manifest><item id="d0" href="c1.xhtml" media-type="application/xhtml+xml"/>
<item id="img" href="images/okladka.jpg" media-type="image/jpeg"/></manifest>
<spine><itemref idref="d0"/></spine></package>"""
    path = make_epub(
        tmp_path / "b.epub",
        {"c1.xhtml": DOC},
        opf_text=opf,
        extra={"OEBPS/images/okladka.jpg": cover},
    )
    found = embedded.extract(path, "epub")
    m = found.meta
    assert m.title == "W pustyni i w puszczy"
    assert m.author == "Henryk Sienkiewicz"
    assert (m.language, m.isbn, m.publisher, m.published_year) == (
        "pl",
        "9788373271890",
        "Greg",
        2010,
    )
    assert (m.series, m.series_index) == ("Lektury", 4.0)
    assert m.description == "Staś i Nel w Afryce."
    assert found.cover == cover and not found.cover_generated
    assert "Zażółć gęślą jaźń" in found.text


def test_epub3_refines_and_cover_image_property(tmp_path: Path) -> None:
    cover = image_bytes(fmt="PNG")
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="uid">urn:isbn:9788308049457</dc:identifier>
<dc:title>Księgi Jakubowe</dc:title>
<dc:creator id="c1">Olga Tokarczuk</dc:creator>
<meta refines="#c1" property="role" scheme="marc:relators">aut</meta>
<dc:creator id="c2">Redaktor</dc:creator>
<meta refines="#c2" property="role" scheme="marc:relators">edt</meta>
<meta property="belongs-to-collection" id="s">Trylogia</meta>
<meta refines="#s" property="group-position">2</meta>
</metadata>
<manifest><item id="d0" href="c1.xhtml" media-type="application/xhtml+xml"/>
<item id="cv" href="cover.png" media-type="image/png" properties="cover-image"/></manifest>
<spine><itemref idref="d0"/></spine></package>"""
    path = make_epub(
        tmp_path / "b.epub", {"c1.xhtml": DOC}, opf_text=opf, extra={"OEBPS/cover.png": cover}
    )
    m = embedded.extract(path, "epub").meta
    assert (m.title, m.author, m.isbn) == ("Księgi Jakubowe", "Olga Tokarczuk", "9788308049457")
    assert (m.series, m.series_index) == ("Trylogia", 2.0)
    assert embedded.extract(path, "epub").cover == cover


def test_broken_files_yield_nothing(tmp_path: Path) -> None:
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"not a zip")
    assert embedded.extract(bad, "epub").meta.is_empty()
    assert embedded.extract(tmp_path / "missing.mobi", "mobi").meta.is_empty()
    (tmp_path / "x.mobi").write_bytes(b"\0" * 200)
    assert embedded.extract(tmp_path / "x.mobi", "mobi").meta.is_empty()


# --- MOBI / AZW3 -------------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["mobi", "azw3"])
def test_mobi_exth(tmp_path: Path, fmt: str) -> None:
    cover = image_bytes()
    path = make_mobi(
        tmp_path / f"b.{fmt}",
        title="Lalka (pełny tytuł)",
        exth={
            100: ["Prus, Bolesław"],
            101: "Wydawnictwo Ćma",
            103: "<p>Wokulski w Warszawie.</p>",
            104: "83-7054-061-9",
            106: "2012-03-01",
            503: "Lalka",
            524: "pl",
        },
        cover=cover,
    )
    found = embedded.extract(path, fmt)
    m = found.meta
    assert (m.title, m.author, m.publisher) == ("Lalka", "Bolesław Prus", "Wydawnictwo Ćma")
    assert (m.isbn, m.published_year, m.language) == ("9788370540616", 2012, "pl")
    assert m.description == "Wokulski w Warszawie."
    assert found.cover == cover
    assert "Treść książki" in found.text


def test_mobi_without_exth_title_uses_full_name_and_locale(tmp_path: Path) -> None:
    path = make_mobi(tmp_path / "b.mobi", title="Chłopi", exth={100: ["Władysław Reymont"]})
    m = embedded.extract(path, "mobi").meta
    assert (m.title, m.author, m.language) == ("Chłopi", "Władysław Reymont", "pl")


# --- FB2 / PDF ---------------------------------------------------------------------------------


def test_fb2_description(tmp_path: Path) -> None:
    cover = image_bytes()
    found = embedded.extract(make_fb2(tmp_path / "b.fb2", cover=cover), "fb2")
    m = found.meta
    assert (m.title, m.author, m.language) == ("Krew elfów", "Andrzej Sapkowski", "pl")
    assert (m.series, m.series_index, m.publisher, m.published_year) == (
        "Wiedźmin",
        3.0,
        "SuperNowa",
        1994,
    )
    assert m.isbn == "9788370540616"
    assert m.description == "Ciri trafia do świątyni Melitele.\n\nDruga część sagi."
    assert found.cover == cover
    assert "Mury Cintry" in found.text


def test_pdf_metadata_isbn_and_rendered_cover(tmp_path: Path) -> None:
    path = make_pdf(
        tmp_path / "b.pdf",
        title="Solaris",
        author="Stanislaw Lem",
        text="Wydanie I\nISBN 978-83-08-04945-7",
    )
    found = embedded.extract(path, "pdf")
    assert (found.meta.title, found.meta.author, found.meta.isbn) == (
        "Solaris",
        "Stanislaw Lem",
        "9788308049457",
    )
    assert found.cover is not None and found.cover.startswith(b"\x89PNG") and found.cover_generated


def test_pdf_junk_metadata_is_dropped(tmp_path: Path) -> None:
    path = make_pdf(
        tmp_path / "b.pdf", title="Microsoft Word - dokument1.doc", author="Administrator", text="x"
    )
    m = embedded.extract(path, "pdf").meta
    assert m.title is None and m.author is None
