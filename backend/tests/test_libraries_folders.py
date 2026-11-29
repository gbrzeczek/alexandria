from tests.conftest import API, Api


def test_library_crud_and_unique_slug(api: Api) -> None:
    a = api.library("Domowa")
    b = api.library("Domowa")
    assert a["slug"] == "domowa" and b["slug"] == "domowa-2"
    r = api.c.patch(f"{API}/libraries/{b['id']}", json={"name": "Praca"})
    assert r.json()["slug"] == "praca"
    assert [lib["name"] for lib in api.c.get(f"{API}/libraries").json()] == ["Domowa", "Praca"]
    assert api.c.delete(f"{API}/libraries/{b['id']}").status_code == 204
    assert len(api.c.get(f"{API}/libraries").json()) == 1


def test_nested_folder_tree(api: Api) -> None:
    lib = api.library("Domowa")
    fant = api.folder(lib["id"], "Fantastyka")
    api.folder(lib["id"], "Lem", fant["id"])
    api.folder(lib["id"], "Klasyka")
    tree = api.c.get(f"{API}/libraries/{lib['id']}/folders").json()
    assert {f["name"]: f["parent_id"] for f in tree} == {
        "Fantastyka": None,
        "Klasyka": None,
        "Lem": fant["id"],
    }
    # Same name under a different parent is fine; duplicate siblings are not (root included).
    assert api.folder(lib["id"], "Lem")["parent_id"] is None
    dup = api.c.post(f"{API}/libraries/{lib['id']}/folders", json={"name": "Lem"})
    assert dup.status_code == 409
    dup = api.c.post(
        f"{API}/libraries/{lib['id']}/folders", json={"name": "Lem", "parent_id": fant["id"]}
    )
    assert dup.status_code == 409


def test_folder_cannot_move_into_own_subtree(api: Api) -> None:
    lib = api.library("Domowa")
    a = api.folder(lib["id"], "A")
    b = api.folder(lib["id"], "B", a["id"])
    c = api.folder(lib["id"], "C", b["id"])
    r = api.c.patch(f"{API}/folders/{a['id']}", json={"parent_id": c["id"]})
    assert r.status_code == 422
    r = api.c.patch(f"{API}/folders/{c['id']}", json={"parent_id": None, "name": "C2"})
    assert r.status_code == 200 and r.json()["parent_id"] is None


def test_folder_from_other_library_rejected(api: Api) -> None:
    a, b = api.library("A"), api.library("B")
    fb = api.folder(b["id"], "Obca")
    r = api.c.post(f"{API}/libraries/{a['id']}/folders", json={"name": "x", "parent_id": fb["id"]})
    assert r.status_code == 422


def test_folder_filter_includes_subfolders(api: Api) -> None:
    lib = api.library("Domowa")
    fant = api.folder(lib["id"], "Fantastyka")
    lem = api.folder(lib["id"], "Lem", fant["id"])
    top = api.add_book(lib["id"], "a.epub")
    nested = api.add_book(lib["id"], "b.epub")
    api.add_book(lib["id"], "c.epub")
    api.c.patch(f"{API}/books/{top}", json={"folder_id": fant["id"]})
    api.c.patch(f"{API}/books/{nested}", json={"folder_id": lem["id"]})
    ids = {b["id"] for b in api.books(lib["id"], folder_id=fant["id"])}
    assert ids == {top, nested}
    ids = {b["id"] for b in api.books(lib["id"], folder_id=fant["id"], include_subfolders=False)}
    assert ids == {top}


def test_deleting_folder_moves_books_to_parent(api: Api) -> None:
    lib = api.library("Domowa")
    fant = api.folder(lib["id"], "Fantastyka")
    lem = api.folder(lib["id"], "Lem", fant["id"])
    book = api.add_book(lib["id"], "solaris.epub")
    api.c.patch(f"{API}/books/{book}", json={"folder_id": lem["id"]})
    assert api.c.delete(f"{API}/folders/{lem['id']}").status_code == 204
    assert api.c.get(f"{API}/books/{book}").json()["folder_id"] == fant["id"]
    assert api.c.delete(f"{API}/folders/{fant['id']}").status_code == 204
    assert api.c.get(f"{API}/books/{book}").json()["folder_id"] is None
    assert api.c.get(f"{API}/libraries/{lib['id']}/folders").json() == []
