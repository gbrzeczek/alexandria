"""Cover normalization and EPUB metadata write-back through the sanitizer."""

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.services import covers
from app.services.metadata import embedded
from app.services.metadata.fields import Metadata
from app.services.metadata.writeback import write_back
from app.services.sanitizer import verify_epub
from tests.books import image_bytes
from tests.epubs import PANGRAM, make_epub, opf, xhtml


def test_normalize_resizes_flattens_and_colours() -> None:
    img = Image.new("RGBA", (1600, 2400), (91, 35, 51, 255))
    img.paste((0, 0, 0, 0), (0, 0, 200, 200))  # transparent corner → parchment
    raw = io.BytesIO()
    img.save(raw, "PNG")
    cover = covers.normalize(raw.getvalue())
    out = Image.open(io.BytesIO(cover.data))
    assert out.format == "WEBP" and out.size == (800, 1200) and out.mode == "RGB"
    assert cover.color == "#5b2333"
    assert len(cover.version) == 12
    assert covers.normalize(raw.getvalue()).version == cover.version  # deterministic


def test_normalize_rejects_bad_input() -> None:
    with pytest.raises(covers.CoverError, match="not an image"):
        covers.normalize(b"<html>nope</html>")
    with pytest.raises(covers.CoverError, match="too small"):
        covers.normalize(image_bytes((20, 30)))


def test_cover_source_ranks() -> None:
    class A:
        cover_path: str | None = None
        cover_source: str | None = None

    a = A()
    assert covers.can_replace(a, "generated")  # type: ignore[arg-type]
    a.cover_path, a.cover_source = "cover.webp", "upload"
    assert not covers.can_replace(a, "provider")  # type: ignore[arg-type]
    a.cover_source = "generated"
    assert covers.can_replace(a, "embedded")  # type: ignore[arg-type]


META = Metadata(
    title="Żółć i łódź: opowieść",
    author="Józef Ćwikła, Anna Żurek",
    language="pl",
    description="Pchnąć w tę łódź jeża lub ośm skrzyń fig.",
    publisher="Wydawnictwo Śląsk",
    isbn="9788373271890",
    published_year=2021,
    series="Saga Łęczycka",
    series_index=2,
)


@pytest.mark.parametrize("version", ["2.0", "3.0"])
def test_writeback_round_trips_polish_metadata_and_cover(tmp_path: Path, version: str) -> None:
    src = make_epub(
        tmp_path / "in.epub",
        {"c1.xhtml": xhtml(f"<h1>Rozdział</h1><p>{PANGRAM}</p>")},
        version=version,
        title="Stary tytuł",
        language="en",
    )
    before = src.read_bytes()
    cover = covers.as_jpeg(covers.normalize(image_bytes()).data)
    dst = tmp_path / "out.epub"
    write_back(src, dst, META, cover, identifier="abc")
    assert src.read_bytes() == before  # input untouched
    assert verify_epub(dst) == []

    found = embedded.extract(dst, "epub")
    m = found.meta
    assert m.title == META.title and m.author == META.author
    assert (m.language, m.isbn, m.publisher, m.published_year) == (
        "pl",
        META.isbn,
        META.publisher,
        2021,
    )
    assert (m.series, m.series_index) == ("Saga Łęczycka", 2.0)
    assert m.description == META.description
    assert found.cover == cover
    with zipfile.ZipFile(dst) as z:
        names = z.namelist()
        assert names[0] == "mimetype"
        opf_text = z.read("OEBPS/content.opf").decode("utf-8")
        assert "Żółć i łódź" in opf_text and "Ã" not in opf_text
        assert opf_text.count("<dc:title") == 1
        assert '<meta name="cover"' in opf_text
        if version == "3.0":
            assert (
                'properties="cover-image"' in opf_text
                and 'property="belongs-to-collection"' in opf_text
            )
        doc = z.read("OEBPS/c1.xhtml").decode("utf-8")
        assert doc.startswith('<?xml version="1.0" encoding="utf-8"?>') and PANGRAM in doc


def test_writeback_replaces_an_existing_cover_in_place(tmp_path: Path) -> None:
    items = [
        ("d0", "c1.xhtml", "application/xhtml+xml"),
        ("img", "okladka.png", "image/png"),
    ]
    text = opf(items, ["d0"]).replace(
        "</metadata>", '<meta name="cover" content="img"/></metadata>'
    )
    src = make_epub(
        tmp_path / "in.epub",
        {"c1.xhtml": xhtml('<img src="okladka.png"/>')},
        opf_text=text,
        extra={"OEBPS/okladka.png": image_bytes(fmt="PNG", color=(0, 0, 200))},
    )
    dst = tmp_path / "out.epub"
    new_cover = covers.as_jpeg(covers.normalize(image_bytes(color=(10, 120, 40))).data)
    write_back(src, dst, Metadata(title="Nowy"), new_cover)
    with zipfile.ZipFile(dst) as z:
        data = z.read("OEBPS/okladka.png")
        assert data.startswith(b"\x89PNG")  # same file, same format: cover pages keep working
        assert "alexandria-cover" not in z.read("OEBPS/content.opf").decode()
    assert Image.open(io.BytesIO(data)).convert("RGB").getpixel((5, 5))[1] > 100


def test_writeback_keeps_other_creators(tmp_path: Path) -> None:
    text = opf([("d0", "c1.xhtml", "application/xhtml+xml")], ["d0"]).replace(
        "</metadata>",
        '<dc:creator xmlns:opf="http://www.idpf.org/2007/opf" opf:role="trl">'
        "Tłumacz Ktoś</dc:creator>"
        "<dc:creator>Stary Autor</dc:creator></metadata>",
    )
    src = make_epub(tmp_path / "in.epub", {"c1.xhtml": xhtml("<p>x</p>")}, opf_text=text)
    dst = tmp_path / "out.epub"
    write_back(src, dst, Metadata(author="Nowa Autorka"), None)
    with zipfile.ZipFile(dst) as z:
        text = z.read("OEBPS/content.opf").decode()
    assert "Tłumacz Ktoś" in text and "Nowa Autorka" in text and "Stary Autor" not in text
