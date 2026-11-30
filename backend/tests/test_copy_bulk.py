from app.core.config import Settings
from tests.conftest import API, Api


def test_copy_to_library_shares_asset(api: Api, settings: Settings) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    fb = api.folder(b["id"], "Do przeczytania")
    book = api.add_book(a["id"], "lalka.epub", author="Bolesław Prus", notes="tom I")
    api.c.patch(f"{API}/books/{book}", json={"is_favorite": True})

    r = api.c.post(
        f"{API}/books/{book}/copy",
        json={"target_library_id": b["id"], "target_folder_id": fb["id"]},
    )
    assert r.status_code == 201, r.text
    clone = r.json()
    assert clone["library_id"] == b["id"] and clone["folder_id"] == fb["id"]
    assert clone["author"] == "Bolesław Prus" and clone["is_favorite"] is False
    src = api.c.get(f"{API}/books/{book}").json()
    dst = api.c.get(f"{API}/books/{clone['id']}").json()
    assert src["asset"]["id"] == dst["asset"]["id"]
    assert dst["notes"] == "tom I"
    assert len(list(settings.files_dir.iterdir())) == 1
    # The copy is searchable in its own library.
    assert [x["id"] for x in api.books(b["id"], q="prus")] == [clone["id"]]

    again = api.c.post(f"{API}/books/{book}/copy", json={"target_library_id": b["id"]})
    assert again.status_code == 409


def test_copy_rejects_folder_of_other_library(api: Api) -> None:
    a, b = api.library("A"), api.library("B")
    fa = api.folder(a["id"], "Tu")
    book = api.add_book(a["id"], "x.epub")
    r = api.c.post(
        f"{API}/books/{book}/copy",
        json={"target_library_id": b["id"], "target_folder_id": fa["id"]},
    )
    assert r.status_code == 422


def test_bulk_move_and_favorite(api: Api) -> None:
    lib = api.library("Domowa")
    folder = api.folder(lib["id"], "Klasyka")
    ids = [api.add_book(lib["id"], f"{n}.epub") for n in "abc"]

    r = api.bulk(lib["id"], book_ids=ids[:2], action="move", folder_id=folder["id"])
    assert r.status_code == 200 and sorted(r.json()["affected"]) == sorted(ids[:2])
    assert {b["id"] for b in api.books(lib["id"], folder_id=folder["id"])} == set(ids[:2])
    api.bulk(lib["id"], book_ids=ids[:1], action="move", folder_id=None)
    assert {b["id"] for b in api.books(lib["id"], folder_id=folder["id"])} == {ids[1]}

    api.bulk(lib["id"], book_ids=ids, action="favorite")
    assert len(api.books(lib["id"], favorite=True)) == 3
    api.bulk(lib["id"], book_ids=ids[1:], action="unfavorite")
    assert [b["id"] for b in api.books(lib["id"], favorite=True)] == [ids[0]]


def test_bulk_copy_skips_books_already_in_target(api: Api) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    ids = [api.add_book(a["id"], f"{n}.epub") for n in "abc"]
    api.c.post(f"{API}/books/{ids[0]}/copy", json={"target_library_id": b["id"]})

    r = api.bulk(a["id"], book_ids=ids, action="copy", target_library_id=b["id"])
    body = r.json()
    assert r.status_code == 200
    assert sorted(body["affected"]) == sorted(ids[1:])
    assert [s["book_id"] for s in body["skipped"]] == [ids[0]]
    assert len(body["created"]) == 2
    assert len(api.books(b["id"])) == 3

    same = api.bulk(a["id"], book_ids=ids, action="copy", target_library_id=a["id"])
    assert same.status_code == 422


def test_bulk_delete_keeps_assets_referenced_elsewhere(api: Api, settings: Settings) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    shared = api.add_book(a["id"], "shared.epub", b"shared-bytes" * 4)
    alone = api.add_book(a["id"], "alone.epub", b"alone-bytes" * 4)
    api.c.post(f"{API}/books/{shared}/copy", json={"target_library_id": b["id"]})
    shared_sha = api.c.get(f"{API}/books/{shared}").json()["asset"]["original_sha256"]
    alone_sha = api.c.get(f"{API}/books/{alone}").json()["asset"]["original_sha256"]

    r = api.bulk(a["id"], book_ids=[shared, alone], action="delete")
    assert r.status_code == 200 and sorted(r.json()["affected"]) == sorted([shared, alone])
    assert api.books(a["id"]) == []
    # Soft delete keeps both assets on disk during the recovery window.
    assert (settings.files_dir / shared_sha / "original.epub").exists()
    assert (settings.files_dir / alone_sha / "original.epub").exists()

    # Permanently purging from trash keeps shared assets and removes orphaned ones.
    r = api.bulk(a["id"], book_ids=[shared, alone], action="purge")
    assert r.status_code == 200 and sorted(r.json()["affected"]) == sorted([shared, alone])
    # Still referenced by the copy in "Praca": files and asset stay.
    assert (settings.files_dir / shared_sha / "original.epub").exists()
    (copy,) = api.books(b["id"])
    assert api.c.get(f"{API}/books/{copy['id']}/files/original").status_code == 200
    # Orphaned asset: removed from disk.
    assert not (settings.files_dir / alone_sha).exists()

    # Permanently deleting the last reference removes the asset too.
    api.c.delete(f"{API}/books/{copy['id']}", params={"permanent": True})
    assert not (settings.files_dir / shared_sha).exists()
    # Re-uploading the file afterwards works and recreates the asset.
    (res,) = api.upload(a["id"], ("shared.epub", b"shared-bytes" * 4))
    assert res["status"] == "added"


def test_deleting_library_keeps_shared_assets(api: Api, settings: Settings) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    book = api.add_book(a["id"], "shared.epub", b"shared-bytes" * 4)
    api.c.post(f"{API}/books/{book}/copy", json={"target_library_id": b["id"]})
    sha = api.c.get(f"{API}/books/{book}").json()["asset"]["original_sha256"]
    assert api.c.delete(f"{API}/libraries/{a['id']}").status_code == 204
    assert (settings.files_dir / sha).exists()
    assert len(api.books(b["id"])) == 1


def test_bulk_rejects_books_from_other_library(api: Api) -> None:
    a, b = api.library("A"), api.library("B")
    mine = api.add_book(a["id"], "a.epub")
    theirs = api.add_book(b["id"], "b.epub")
    r = api.bulk(a["id"], book_ids=[mine, theirs], action="delete")
    assert r.status_code == 404
    assert len(api.books(a["id"])) == 1 and len(api.books(b["id"])) == 1


def test_bulk_move_rejects_foreign_folder(api: Api) -> None:
    a, b = api.library("A"), api.library("B")
    fb = api.folder(b["id"], "Obca")
    mine = api.add_book(a["id"], "a.epub")
    assert api.bulk(a["id"], book_ids=[mine], action="move", folder_id=fb["id"]).status_code == 422
