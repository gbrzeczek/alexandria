import hashlib
import os
import stat

from app.core.config import Settings
from tests.conftest import API, Api

EPUB = b"PK\x03\x04 fake epub bytes " * 10


def test_upload_stores_immutable_original_by_sha256(api: Api, settings: Settings) -> None:
    lib = api.library("Domowa")
    (res,) = api.upload(lib["id"], ("Lalka_[retail].epub", EPUB))
    assert res["status"] == "added"
    assert res["book"]["title"] == "Lalka" and res["book"]["format"] == "epub"
    sha = hashlib.sha256(EPUB).hexdigest()
    original = settings.files_dir / sha / "original.epub"
    assert original.read_bytes() == EPUB
    assert not os.stat(original).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    detail = api.c.get(f"{API}/books/{res['book']['id']}").json()
    assert detail["asset"]["original_sha256"] == sha
    assert detail["asset"]["original_filename"] == "Lalka_[retail].epub"
    download = api.c.get(f"{API}/books/{res['book']['id']}/files/original")
    assert download.content == EPUB


def test_duplicate_in_same_library_is_skipped(api: Api) -> None:
    lib = api.library("Domowa")
    (first,) = api.upload(lib["id"], ("lalka.epub", EPUB))
    (again,) = api.upload(lib["id"], ("renamed-copy.epub", EPUB))
    assert again["status"] == "skipped"
    assert again["existing_book_id"] == first["book"]["id"]
    assert len(api.books(lib["id"])) == 1


def test_same_file_in_other_library_reuses_asset(api: Api, settings: Settings) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    (ra,) = api.upload(a["id"], ("lalka.epub", EPUB))
    (rb,) = api.upload(b["id"], ("lalka.epub", EPUB))
    assert rb["status"] == "added"
    da = api.c.get(f"{API}/books/{ra['book']['id']}").json()
    db = api.c.get(f"{API}/books/{rb['book']['id']}").json()
    assert da["asset"]["id"] == db["asset"]["id"]
    assert [x["library_name"] for x in da["also_in"]] == ["Praca"]
    assert len(list(settings.files_dir.iterdir())) == 1


def test_multi_file_upload_reports_each_file(api: Api) -> None:
    lib = api.library("Domowa")
    folder = api.folder(lib["id"], "Klasyka")
    results = api.upload(
        lib["id"],
        ("a.epub", b"one" * 5),
        ("b.pdf", b"two" * 5),
        ("a-again.epub", b"one" * 5),
        ("notes.exe", b"nope"),
        ("empty.txt", b""),
        folder_id=folder["id"],
    )
    assert [r["status"] for r in results] == ["added", "added", "skipped", "rejected", "rejected"]
    assert all(b["folder_id"] == folder["id"] for b in api.books(lib["id"]))


def test_oversized_upload_rejected_and_not_kept(api: Api, settings: Settings) -> None:
    lib = api.library("Domowa")
    (res,) = api.upload(lib["id"], ("huge.pdf", b"x" * (settings.max_upload_bytes + 1)))
    assert res["status"] == "rejected"
    assert list(settings.tmp_dir.iterdir()) == []
    assert not settings.files_dir.exists() or list(settings.files_dir.iterdir()) == []


def test_upload_into_foreign_folder_rejected(api: Api) -> None:
    a, b = api.library("A"), api.library("B")
    fb = api.folder(b["id"], "Obca")
    r = api.c.post(
        f"{API}/libraries/{a['id']}/books/upload",
        files=[("files", ("x.epub", b"abc", "application/epub+zip"))],
        data={"folder_id": str(fb["id"])},
    )
    assert r.status_code == 422
