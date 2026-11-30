"""Reading progress persistence (PUT /books/{id}/progress and PATCH /books/{id})."""

from pathlib import Path

from app.services.worker import Worker
from tests.conftest import API, Api
from tests.epubs import PANGRAM, make_epub, xhtml


def test_set_and_clear_reading_progress(api: Api) -> None:
    lib = api.library("Reading")
    book_id = api.add_book(lib["id"], "Lalka.epub")

    # New books start with no progress recorded.
    detail = api.c.get(f"{API}/books/{book_id}").json()
    assert detail["reading_progress"] is None
    assert detail["reading_cfi"] is None

    # Save progress + CFI via PUT /books/{id}/progress.
    cfi = "epubcfi(/6/8[chap2]!/4/2/1:42)"
    r = api.c.put(f"{API}/books/{book_id}/progress", json={"progress": 0.42, "cfi": cfi})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["reading_progress"] == 0.42
    assert out["reading_cfi"] == cfi

    # Appears in library listing and book detail.
    listed = api.books(lib["id"])
    assert listed[0]["reading_progress"] == 0.42
    assert listed[0]["reading_cfi"] == cfi

    # Does not queue a writeback job.
    jobs = api.c.get(f"{API}/jobs").json()["items"]
    assert not any(j["type"] == "writeback" for j in jobs)

    # Clear progress back to unread.
    r = api.c.put(f"{API}/books/{book_id}/progress", json={"progress": None, "cfi": None})
    assert r.status_code == 200
    assert r.json()["reading_progress"] is None
    assert r.json()["reading_cfi"] is None


def test_reading_progress_validation_and_library_isolation(api: Api) -> None:
    lib1 = api.library("One")
    lib2 = api.library("Two")
    book_id = api.add_book(lib1["id"], "Book.epub")

    # Out-of-range values are rejected.
    assert api.c.put(f"{API}/books/{book_id}/progress", json={"progress": 1.5}).status_code == 422
    assert api.c.put(f"{API}/books/{book_id}/progress", json={"progress": -0.1}).status_code == 422

    # Progress is per library book row, not copied across libraries.
    api.c.put(
        f"{API}/books/{book_id}/progress",
        json={"progress": 0.75, "cfi": "epubcfi(/6/12!/4/2)"},
    )
    clone = api.c.post(f"{API}/books/{book_id}/copy", json={"target_library_id": lib2["id"]})
    assert clone.status_code == 201
    assert clone.json()["reading_progress"] is None
    assert clone.json()["reading_cfi"] is None


def test_epub_download_answers_if_none_match(api: Api, worker: Worker, tmp_path: Path) -> None:
    """The app checks the copy it saved for offline reading with the EPUB's ETag."""
    lib = api.library("Offline")
    docs = {"ch1.xhtml": xhtml(f"<h1>Rozdział</h1><p>{PANGRAM}</p>")}
    data = make_epub(tmp_path / "in.epub", docs).read_bytes()
    book_id = api.add_book(lib["id"], "Lalka.epub", data)
    worker.drain()

    first = api.c.get(f"{API}/books/{book_id}/files/epub")
    assert first.status_code == 200
    etag = first.headers["etag"]

    same = api.c.get(f"{API}/books/{book_id}/files/epub", headers={"If-None-Match": etag})
    assert same.status_code == 304
    assert same.headers["etag"] == etag
    assert same.content == b""

    other = api.c.get(f"{API}/books/{book_id}/files/epub", headers={"If-None-Match": '"stale"'})
    assert other.status_code == 200
    assert other.content == first.content
