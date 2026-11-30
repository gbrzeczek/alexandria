"""Soft delete, 14-day trash recovery, permanent purge, and automatic cleanup."""

from datetime import timedelta

from fastapi import FastAPI
from sqlalchemy import update

from app.core.config import Settings
from app.models import Book, utcnow
from app.services import trash as trash_service
from tests.conftest import API, Api


def test_soft_delete_and_restore_round_trip(api: Api, settings: Settings) -> None:
    lib = api.library("Domowa")
    folder = api.folder(lib["id"], "Klasyka")
    book_id = api.add_book(
        lib["id"], "Prus - Lalka.epub", b"lalka-bytes" * 4, folder_id=folder["id"]
    )
    sha = api.c.get(f"{API}/books/{book_id}").json()["asset"]["original_sha256"]

    # Soft delete hides the book from listings, detail, search, and counts, but keeps files.
    assert api.c.delete(f"{API}/books/{book_id}").status_code == 204
    assert api.books(lib["id"]) == []
    assert api.c.get(f"{API}/books/{book_id}").status_code == 404
    assert api.books(lib["id"], q="Lalka") == []
    assert (settings.files_dir / sha / "original.epub").exists()

    libs = api.c.get(f"{API}/libraries").json()
    assert libs[0]["book_count"] == 0 and libs[0]["trash_count"] == 1
    folders = api.c.get(f"{API}/libraries/{lib['id']}/folders").json()
    assert folders[0]["book_count"] == 0

    # Trash lists the book with deleted_at and retention_days.
    trash = api.c.get(f"{API}/libraries/{lib['id']}/trash").json()
    assert trash["total"] == 1
    assert trash["retention_days"] == 14
    assert trash["items"][0]["id"] == book_id
    assert trash["items"][0]["deleted_at"] is not None

    # Restore brings the book back into its folder and search index.
    restored = api.c.post(f"{API}/books/{book_id}/restore")
    assert restored.status_code == 200
    assert restored.json()["deleted_at"] is None
    assert restored.json()["folder_id"] == folder["id"]
    assert len(api.books(lib["id"])) == 1
    assert len(api.books(lib["id"], q="Lalka")) == 1
    assert api.c.get(f"{API}/libraries/{lib['id']}/trash").json()["total"] == 0

    # Restoring an active book is rejected.
    assert api.c.post(f"{API}/books/{book_id}/restore").status_code == 422


def test_reupload_and_copy_restore_trashed_book(api: Api) -> None:
    a, b = api.library("A"), api.library("B")
    data = b"same-epub-content" * 4
    book_a = api.add_book(a["id"], "Solaris.epub", data)
    api.c.delete(f"{API}/books/{book_a}")
    assert api.books(a["id"]) == []

    # Re-uploading the same file into library A restores the trashed row instead of failing.
    (res,) = api.upload(a["id"], ("Solaris.epub", data))
    assert res["status"] == "added"
    assert res["book"]["id"] == book_a
    assert api.c.get(f"{API}/libraries/{a['id']}/trash").json()["total"] == 0

    # Copying into a library where the same asset is in trash restores it cleanly.
    book_b = api.add_book(b["id"], "Solaris.epub", data)
    api.c.delete(f"{API}/books/{book_b}")
    copied = api.c.post(f"{API}/books/{book_a}/copy", json={"target_library_id": b["id"]})
    assert copied.status_code == 201
    assert copied.json()["id"] == book_b
    assert len(api.books(b["id"])) == 1


def test_empty_trash_and_shared_asset_safety(api: Api, settings: Settings) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    shared = api.add_book(a["id"], "shared.epub", b"shared-data" * 4)
    alone = api.add_book(a["id"], "alone.epub", b"alone-data" * 4)
    copy_b = api.c.post(f"{API}/books/{shared}/copy", json={"target_library_id": b["id"]}).json()[
        "id"
    ]
    shared_sha = api.c.get(f"{API}/books/{shared}").json()["asset"]["original_sha256"]
    alone_sha = api.c.get(f"{API}/books/{alone}").json()["asset"]["original_sha256"]

    # Soft-delete both in A, and also soft-delete the copy in B.
    api.bulk(a["id"], book_ids=[shared, alone], action="delete")
    api.c.delete(f"{API}/books/{copy_b}")

    # Emptying A's trash removes alone's files, but keeps shared's because B's trash holds it.
    res = api.c.post(f"{API}/libraries/{a['id']}/trash/empty")
    assert res.status_code == 200 and res.json() == {"purged": 2}
    assert not (settings.files_dir / alone_sha).exists()
    assert (settings.files_dir / shared_sha).exists()

    # Emptying B's trash removes shared's files too.
    res_b = api.c.post(f"{API}/libraries/{b['id']}/trash/empty")
    assert res_b.status_code == 200 and res_b.json() == {"purged": 1}
    assert not (settings.files_dir / shared_sha).exists()


def test_expired_trash_cleanup_purges_after_14_days(
    api: Api, app: FastAPI, settings: Settings
) -> None:
    lib = api.library("Domowa")
    old_id = api.add_book(lib["id"], "old.epub", b"old-book-bytes" * 4)
    fresh_id = api.add_book(lib["id"], "fresh.epub", b"fresh-book-bytes" * 4)
    old_sha = api.c.get(f"{API}/books/{old_id}").json()["asset"]["original_sha256"]
    fresh_sha = api.c.get(f"{API}/books/{fresh_id}").json()["asset"]["original_sha256"]

    api.bulk(lib["id"], book_ids=[old_id, fresh_id], action="delete")

    # Backdate old_id to 15 days ago and fresh_id to 5 days ago.
    with app.state.db.sessionmaker() as s:
        s.execute(
            update(Book).where(Book.id == old_id).values(deleted_at=utcnow() - timedelta(days=15))
        )
        s.execute(
            update(Book).where(Book.id == fresh_id).values(deleted_at=utcnow() - timedelta(days=5))
        )
        s.commit()

    purged = trash_service.run_cleanup(app.state.db, app.state.storage, timedelta(days=14))
    assert purged == 1
    assert not (settings.files_dir / old_sha).exists()
    assert (settings.files_dir / fresh_sha).exists()

    trash = api.c.get(f"{API}/libraries/{lib['id']}/trash").json()
    assert [b["id"] for b in trash["items"]] == [fresh_id]


def test_bulk_restore_from_trash(api: Api) -> None:
    lib = api.library("Domowa")
    b1 = api.add_book(lib["id"], "one.epub", b"one-bytes" * 4)
    b2 = api.add_book(lib["id"], "two.epub", b"two-bytes" * 4)
    api.bulk(lib["id"], book_ids=[b1, b2], action="delete")
    assert api.books(lib["id"]) == []

    r = api.bulk(lib["id"], book_ids=[b1, b2], action="restore")
    assert r.status_code == 200 and sorted(r.json()["affected"]) == sorted([b1, b2])
    assert len(api.books(lib["id"])) == 2
    assert api.c.get(f"{API}/libraries/{lib['id']}/trash").json()["total"] == 0
