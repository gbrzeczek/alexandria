import hashlib
import zipfile
from pathlib import Path

import pytest

from app.services.sanitizer import (
    SanitizeError,
    decode_text,
    fix_mojibake,
    guess_language,
    sanitize_epub,
    verify_epub,
)
from tests.epubs import PANGRAM, make_epub, opf, read, xhtml

DECL = b'<?xml version="1.0" encoding="utf-8"?>'


def _doc(out: Path, name: str = "OEBPS/ch1.xhtml") -> str:
    data = read(out, name)
    assert data.startswith(DECL)
    assert b'<meta charset="utf-8"/>' in data
    return data.decode("utf-8")


@pytest.mark.parametrize("encoding", ["cp1250", "iso-8859-2"])
def test_legacy_encoded_documents_are_reencoded_to_utf8(tmp_path: Path, encoding: str) -> None:
    label = {"cp1250": "windows-1250", "iso-8859-2": "iso-8859-2"}[encoding]
    body = xhtml(f"<p>{PANGRAM}</p>", decl=label).encode(encoding)
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": body})
    report = sanitize_epub(src, tmp_path / "out.epub")
    text = _doc(tmp_path / "out.epub")
    assert PANGRAM in text
    assert report.reencoded == {"OEBPS/ch1.xhtml": encoding}
    assert verify_epub(tmp_path / "out.epub") == []


@pytest.mark.parametrize("encoding", ["cp1250", "iso-8859-2"])
def test_undeclared_legacy_encoding_is_detected(tmp_path: Path, encoding: str) -> None:
    body = xhtml(f"<p>{PANGRAM}</p><p>{PANGRAM}</p>").encode(encoding)
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": body})
    sanitize_epub(src, tmp_path / "out.epub")
    assert PANGRAM in _doc(tmp_path / "out.epub")


def test_mislabelled_charset_meta_is_replaced(tmp_path: Path) -> None:
    head = (
        '<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1"/><title>t</title>'
    )
    body = xhtml(f"<p>{PANGRAM}</p>", head=head).encode("cp1250")
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": body})
    sanitize_epub(src, tmp_path / "out.epub")
    text = _doc(tmp_path / "out.epub")
    assert PANGRAM in text
    assert "iso-8859-1" not in text and "http-equiv" not in text
    assert text.count("charset") == 1


def test_utf8_documents_round_trip_unchanged_text(tmp_path: Path) -> None:
    src = make_epub(
        tmp_path / "in.epub", {"ch1.xhtml": xhtml(f"<h1>Rozdział</h1><p>{PANGRAM}</p>")}
    )
    report = sanitize_epub(src, tmp_path / "out.epub")
    text = _doc(tmp_path / "out.epub")
    assert PANGRAM in text and "Rozdział" in text
    assert report.reencoded == {} and report.mojibake_fixed == []


def test_double_encoded_utf8_mojibake_is_repaired(tmp_path: Path) -> None:
    garbled = PANGRAM.encode("utf-8").decode("cp1252", errors="replace")
    assert "Å‚" in garbled  # ł seen through cp1252
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": xhtml(f"<p>{garbled}</p>")})
    report = sanitize_epub(src, tmp_path / "out.epub")
    assert report.mojibake_fixed == ["OEBPS/ch1.xhtml"]
    text = _doc(tmp_path / "out.epub")
    for word in ("Zażółć", "gęślą", "jaźń", "łódź", "jeża"):
        assert word in text


def test_fix_mojibake_leaves_legitimate_text_alone() -> None:
    for s in ("Ångström", "café — “quoted”", PANGRAM, "Ã alone", "naïve façade"):
        assert fix_mojibake(s) == (s, 0)


def test_decode_text_handles_boms() -> None:
    assert decode_text("﻿żółw".encode())[0] == "żółw"
    assert decode_text("żółw".encode("utf-16"))[0] == "żółw"


def test_broken_html_is_rebuilt_as_xhtml(tmp_path: Path) -> None:
    broken = "<html><head><title>x</title></head><body><p>Łódź&nbsp;i&hellip;<br><p>dwa</body>"
    src = make_epub(tmp_path / "in.epub", {"ch1.html": broken})
    report = sanitize_epub(src, tmp_path / "out.epub")
    assert report.rebuilt_markup == ["OEBPS/ch1.html"]
    text = _doc(tmp_path / "out.epub", "OEBPS/ch1.html")
    assert "Łódź i…" in text
    assert 'xmlns="http://www.w3.org/1999/xhtml"' in text
    # media type fixed in the OPF
    assert b'media-type="application/xhtml+xml"' in read(tmp_path / "out.epub", "OEBPS/content.opf")


def test_namespaceless_xhtml_gets_namespace_and_head(tmp_path: Path) -> None:
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": "<html><body><p>żółw</p></body></html>"})
    sanitize_epub(src, tmp_path / "out.epub")
    text = _doc(tmp_path / "out.epub")
    assert '<html xmlns="http://www.w3.org/1999/xhtml">' in text
    assert "<head>" in text and "<title>" in text


def test_mimetype_first_and_stored(tmp_path: Path) -> None:
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": xhtml("<p>a</p>")}, mimetype=False)
    sanitize_epub(src, tmp_path / "out.epub")
    with zipfile.ZipFile(tmp_path / "out.epub") as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"


def test_missing_files_are_dropped_and_ncx_generated(tmp_path: Path) -> None:
    items = [
        ("a", "ch1.xhtml", "application/xhtml+xml"),
        ("b", "missing.xhtml", "application/xhtml+xml"),
    ]
    src = make_epub(
        tmp_path / "in.epub",
        {"ch1.xhtml": xhtml("<h1>Początek</h1><p>tekst</p>")},
        opf_text=opf(items, ["a", "b", "ghost"], toc="ncx"),
    )
    report = sanitize_epub(src, tmp_path / "out.epub")
    assert len(report.warnings) >= 2 and report.generated_toc == "NCX"
    opf_out = read(tmp_path / "out.epub", "OEBPS/content.opf").decode()
    assert "missing.xhtml" not in opf_out and 'idref="b"' not in opf_out
    ncx = read(tmp_path / "out.epub", "OEBPS/toc.ncx").decode()
    assert "<text>Początek</text>" in ncx and 'src="ch1.xhtml"' in ncx
    assert verify_epub(tmp_path / "out.epub") == []


def test_epub3_without_nav_gets_one(tmp_path: Path) -> None:
    src = make_epub(
        tmp_path / "in.epub", {"ch1.xhtml": xhtml("<h2>Wstęp</h2>")}, version="3.0", language="pl"
    )
    report = sanitize_epub(src, tmp_path / "out.epub")
    assert report.generated_toc == "navigation document"
    nav = read(tmp_path / "out.epub", "OEBPS/nav.xhtml").decode()
    assert nav.startswith(DECL.decode()) and '<meta charset="utf-8"/>' in nav
    assert '<a href="ch1.xhtml">Wstęp</a>' in nav
    assert 'properties="nav"' in read(tmp_path / "out.epub", "OEBPS/content.opf").decode()


def test_missing_language_and_title_are_filled(tmp_path: Path) -> None:
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": xhtml(f"<p>{PANGRAM * 3}</p>")}, title=None)
    report = sanitize_epub(src, tmp_path / "out.epub", title="Pan Tadeusz")
    opf_out = read(tmp_path / "out.epub", "OEBPS/content.opf").decode()
    assert "<dc:language>pl</dc:language>" in opf_out
    assert "<dc:title>Pan Tadeusz</dc:title>" in opf_out
    assert report.language == "pl" and report.title == "Pan Tadeusz"


def test_css_is_reencoded(tmp_path: Path) -> None:
    css = '@charset "windows-1250";\n/* Czcionka: Łódź */ p { margin: 0 }'.encode("cp1250")
    items = [("a", "ch1.xhtml", "application/xhtml+xml"), ("c", "s.css", "text/css")]
    src = make_epub(
        tmp_path / "in.epub",
        {"ch1.xhtml": xhtml("<p>x</p>"), "s.css": css},
        opf_text=opf(items, ["a"]),
    )
    sanitize_epub(src, tmp_path / "out.epub")
    out_css = read(tmp_path / "out.epub", "OEBPS/s.css").decode("utf-8")
    assert out_css.startswith('@charset "utf-8";') and "Łódź" in out_css


def test_source_is_never_modified(tmp_path: Path) -> None:
    src = make_epub(tmp_path / "in.epub", {"ch1.xhtml": xhtml("<p>a</p>").encode("cp1250")})
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    sanitize_epub(src, tmp_path / "out.epub")
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    with pytest.raises(ValueError):
        sanitize_epub(src, src)


def test_not_a_zip_and_empty_spine_fail_cleanly(tmp_path: Path) -> None:
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"PK\x03\x04 not really")
    with pytest.raises(SanitizeError, match="ZIP"):
        sanitize_epub(bad, tmp_path / "out.epub")
    empty = make_epub(tmp_path / "e.epub", {}, opf_text=opf([], []))
    with pytest.raises(SanitizeError, match="no readable content"):
        sanitize_epub(empty, tmp_path / "out2.epub")
    assert not (tmp_path / "out2.epub").exists()


def test_drm_protected_epub_is_rejected(tmp_path: Path) -> None:
    enc = (
        '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
        'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData>'
        '<enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
        "</enc:EncryptedData></encryption>"
    )
    src = make_epub(
        tmp_path / "in.epub", {"ch1.xhtml": "x"}, extra={"META-INF/encryption.xml": enc}
    )
    with pytest.raises(SanitizeError, match="DRM"):
        sanitize_epub(src, tmp_path / "out.epub")


def test_guess_language() -> None:
    assert guess_language(PANGRAM) == "pl"
    assert guess_language("The quick brown fox jumps over the lazy dog") == "en"
