"""The enrich / cover / writeback jobs and their endpoints, with every HTTP call mocked."""

import json
import zipfile
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.services.metadata import embedded
from app.services.worker import Worker
from tests.books import image_bytes, make_mobi
from tests.conftest import API, Api, use_transport
from tests.epubs import PANGRAM, make_epub, xhtml
from tests.fakes import FakeFactory
from tests.test_metadata_providers import BN_LALKA, GOOGLE_DOLL, OPEN_LIBRARY

COVER_JPEG = image_bytes((400, 600), color=(30, 60, 120))


class Net:
    """Mock transport routing by host; records every request."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.down: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        host = request.url.host
        if host in self.down:
            return httpx.Response(503)
        if host == "data.bn.org.pl":
            return httpx.Response(200, json=BN_LALKA)
        if host == "www.googleapis.com":
            return httpx.Response(200, json=GOOGLE_DOLL)
        if host == "openlibrary.org":
            return httpx.Response(200, json=OPEN_LIBRARY)
        if host in ("covers.openlibrary.org", "img.example.org"):
            if request.url.path.endswith("missing.jpg"):
                return httpx.Response(404)
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=COVER_JPEG)
        raise AssertionError(f"unexpected request to {request.url}")

    def hosts(self) -> set[str]:
        return {r.url.host for r in self.seen}


@pytest.fixture
def net(app: FastAPI) -> Net:
    n = Net()
    use_transport(app, httpx.MockTransport(n))
    return n


def epub_bytes(tmp_path: Any, *, title: str | None = "Lalka", language: str | None = "pl") -> bytes:
    path = make_epub(
        tmp_path / "src.epub",
        {"c1.xhtml": xhtml(f"<p>{PANGRAM}</p>")},
        title=title,
        language=language,
    )
    return path.read_bytes()


def job_detail(api: Api, job_id: int) -> dict[str, Any]:
    return api.c.get(f"{API}/jobs/{job_id}").json()


def book(api: Api, book_id: int) -> dict[str, Any]:
    return api.c.get(f"{API}/books/{book_id}").json()


def epub_meta(app: FastAPI, b: dict[str, Any]) -> embedded.Embedded:
    path = app.state.storage.asset_dir(b["asset"]["original_sha256"]) / "book.epub"
    return embedded.extract(path, "epub")


def test_enrich_lists_candidates_without_changing_the_book(
    api: Api, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Prus - Lalka.epub", epub_bytes(tmp_path))
    worker.drain()  # conversion
    r = api.c.post(f"{API}/books/{book_id}/enrich", json={})
    assert r.status_code == 202, r.text
    job = r.json()
    assert (job["type"], job["status"], job["book_id"]) == ("enrich", "queued", book_id)
    assert api.c.post(f"{API}/books/{book_id}/enrich", json={"auto_apply": True}).status_code == 409

    worker.drain()
    done = job_detail(api, job["id"])
    assert done["status"] == "succeeded", done["log_text"]
    cands = done["result"]["candidates"]
    assert [c["provider"] for c in cands] == ["bn", "open_library", "google_books"]
    assert cands[0]["meta"]["publisher"] == "Państwowy Instytut Wydawniczy"
    assert done["result"]["providers"] == {
        "bn": "1 found",
        "google_books": "1 found",
        "open_library": "1 found",
    }
    b = book(api, book_id)
    assert b["title"] == "Lalka" and b["publisher"] is None  # candidates only
    assert b["metadata_sources"]["title"] == "embedded"
    assert b["enriched_at"] is not None


def test_auto_apply_fills_gaps_cover_and_epub_but_keeps_edits(
    api: Api, app: FastAPI, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "lalka.epub", epub_bytes(tmp_path, title=None, language=None))
    worker.drain()
    r = api.c.patch(f"{API}/books/{book_id}", json={"author": "B. Prus", "isbn": "83-06-02432-X"})
    assert r.json()["metadata_sources"]["author"] == "user"
    worker.drain()  # write-back after the edit
    api.c.post(f"{API}/books/{book_id}/enrich", json={"auto_apply": True})
    worker.drain()

    b = book(api, book_id)
    assert b["author"] == "B. Prus"  # typed by the operator: kept
    assert b["publisher"] == "Państwowy Instytut Wydawniczy"
    assert b["published_year"] == 1975 and b["series"] == "Biblioteka Klasyki Polskiej i Obcej"
    assert b["metadata_sources"]["publisher"] == "provider:bn"
    assert b["has_cover"] and b["cover_color"] and b["cover_version"]
    assert b["asset"]["cover_source"] == "provider"
    found = epub_meta(app, b)
    assert found.meta.publisher == "Państwowy Instytut Wydawniczy"
    assert found.meta.author == "B. Prus"
    assert found.cover is not None

    r = api.c.get(f"{API}/books/{book_id}/files/cover", params={"v": b["cover_version"]})
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert "immutable" in r.headers["cache-control"]
    assert api.c.get(f"{API}/books/{book_id}/files/cover").headers["cache-control"] == "no-cache"


def test_embedded_metadata_and_cover_from_mobi(
    api: Api, app: FastAPI, worker: Worker, tmp_path: Any
) -> None:
    app.state.settings.enrich_on_upload = True
    api.c.patch(f"{API}/settings", json={"metadata": {"lookup_on_upload": False}})
    path = make_mobi(
        tmp_path / "x.mobi",
        title="Chłopi",
        exth={100: ["Reymont, Władysław"], 524: "pl", 103: "Powieść o wsi Lipce."},
        cover=COVER_JPEG,
    )
    lib = api.library("Domowa")
    (res,) = api.upload(lib["id"], ("chlopi_[ebook].mobi", path.read_bytes()))
    assert res["book"]["title"] == "Chlopi"
    worker.drain()  # convert (fails: no Calibre in tests), then enrich (offline)
    b = book(api, res["book"]["id"])
    assert (b["title"], b["author"], b["language"]) == ("Chłopi", "Władysław Reymont", "pl")
    assert b["description"] == "Powieść o wsi Lipce."
    assert b["has_cover"] and b["asset"]["cover_source"] == "embedded"
    jobs = api.c.get(f"{API}/jobs").json()["items"]
    assert sorted(j["type"] for j in jobs) == ["convert", "enrich"]


def test_failed_provider_degrades_gracefully(
    api: Api, worker: Worker, net: Net, tmp_path: Any
) -> None:
    net.down = {"data.bn.org.pl", "www.googleapis.com"}
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path))
    job = api.c.post(f"{API}/books/{book_id}/enrich", json={}).json()
    worker.drain()
    done = job_detail(api, job["id"])
    assert done["status"] == "succeeded"
    assert done["result"]["providers"]["bn"] == "unavailable: HTTP 503"
    assert [c["provider"] for c in done["result"]["candidates"]] == ["open_library"]
    assert "Biblioteka Narodowa: HTTP 503; skipped" in done["log_text"]


def test_search_again_by_isbn_and_provider_settings(
    api: Api, worker: Worker, net: Net, tmp_path: Any
) -> None:
    api.c.patch(
        f"{API}/settings",
        json={
            "metadata": {"providers": {"bn": True, "google_books": False, "open_library": False}}
        },
    )
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "x.epub", epub_bytes(tmp_path, title="Coś"))
    job = api.c.post(f"{API}/books/{book_id}/enrich", json={"query": "83-06-02432-X"}).json()
    worker.drain()
    done = job_detail(api, job["id"])
    assert done["result"]["query"]["isbn"] == "9788306024326"
    assert [r.url.host for r in net.seen] == ["data.bn.org.pl"]
    assert "isbnIssn=9788306024326" in str(net.seen[0].url)
    s = api.c.get(f"{API}/settings").json()["metadata"]
    assert s["providers"] == {
        "bn": True,
        "google_books": False,
        "open_library": False,
    }


def test_apply_chosen_candidate_and_cover(
    api: Api, app: FastAPI, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path))
    worker.drain()
    api.c.patch(f"{API}/books/{book_id}", json={"title": "Moja Lalka"})
    worker.drain()
    r = api.c.post(
        f"{API}/books/{book_id}/enrich/apply",
        json={
            "provider": "open_library",
            "fields": {"title": "Lalka", "published_year": 1890, "isbn": "830602432X"},
            "cover_url": "https://covers.openlibrary.org/b/id/912117-L.jpg",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["book"]["title"] == "Lalka"  # applied in the request: instant
    assert body["book"]["isbn"] == "9788306024326"
    assert body["book"]["metadata_sources"]["title"] == "applied:open_library"
    assert body["job"]["type"] == "cover"
    worker.drain()
    b = book(api, book_id)
    assert b["has_cover"] and b["asset"]["cover_source"] == "applied:open_library"
    found = epub_meta(app, b)
    assert found.meta.title == "Lalka" and found.meta.published_year == 1890 and found.cover


def test_upload_and_url_cover(api: Api, worker: Worker, net: Net, tmp_path: Any) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path))
    worker.drain()
    r = api.c.put(
        f"{API}/books/{book_id}/cover",
        files={"file": ("c.png", image_bytes(fmt="PNG"), "image/png")},
    )
    assert r.status_code == 200, r.text
    first = r.json()["book"]["cover_version"]
    assert r.json()["book"]["has_cover"] and r.json()["job"]["type"] == "writeback"
    bad = api.c.put(
        f"{API}/books/{book_id}/cover", files={"file": ("c.txt", b"hello", "text/plain")}
    )
    assert bad.status_code == 422 and "not an image" in bad.json()["detail"]

    r = api.c.put(f"{API}/books/{book_id}/cover", json={"url": "https://img.example.org/a.jpg"})
    job = r.json()["job"]
    assert job["type"] == "cover" and job["status"] == "queued"
    worker.drain()
    assert job_detail(api, job["id"])["status"] == "succeeded"
    assert book(api, book_id)["cover_version"] != first

    r = api.c.put(
        f"{API}/books/{book_id}/cover", json={"url": "https://img.example.org/missing.jpg"}
    )
    worker.drain()
    failed = job_detail(api, r.json()["job"]["id"])
    assert (
        failed["status"] == "failed" and failed["error_message"] == "The server answered HTTP 404"
    )
    assert api.c.put(f"{API}/books/{book_id}/cover", json={"url": "ftp://x"}).status_code == 422


def test_edit_queues_writeback_into_shared_epub(
    api: Api, app: FastAPI, worker: Worker, tmp_path: Any
) -> None:
    a, b_lib = api.library("A"), api.library("B")
    data = epub_bytes(tmp_path)
    book_a = api.add_book(a["id"], "Lalka.epub", data)
    book_b = api.add_book(b_lib["id"], "Lalka.epub", data)
    worker.drain()
    api.c.patch(f"{API}/books/{book_a}", json={"title": "Lalka (A)", "notes": "x"})
    api.c.patch(f"{API}/books/{book_b}", json={"title": "Lalka (B)"})
    jobs = api.c.get(f"{API}/jobs", params={"status": "queued"}).json()["items"]
    assert [j["type"] for j in jobs] == ["writeback"]  # one per asset; last writer wins
    worker.drain()
    assert epub_meta(app, book(api, book_a)).meta.title == "Lalka (B)"
    api.c.patch(f"{API}/books/{book_a}", json={"notes": "only notes"})
    assert api.c.get(f"{API}/jobs", params={"status": "queued"}).json()["total"] == 0


def test_conversion_embeds_current_metadata(
    api: Api, app: FastAPI, worker: Worker, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path), author="Bolesław Prus")
    worker.drain()
    api.c.post(f"{API}/books/{book_id}/convert", json={"mode": "auto"})
    worker.drain()
    assert epub_meta(app, book(api, book_id)).meta.author == "Bolesław Prus"


def test_ai_cleanup_when_only_the_filename_is_known(
    api: Api, app: FastAPI, worker: Worker, tmp_path: Any
) -> None:
    api.c.patch(
        f"{API}/settings", json={"ai": {"text": {"base_url": "https://llm.example", "model": "m"}}}
    )
    reply = json.dumps(
        {"title": "Ziemia obiecana", "author": "Władysław Reymont", "language": "pl", "isbn": None}
    )
    fake = FakeFactory({"text": lambda _m: reply})
    app.state.enrich_handler.llm_factory = fake
    lib = api.library("Domowa")
    book_id = api.add_book(
        lib["id"], "zo_reymont_final.txt", "Rozdział I\nŁódź budziła się.".encode()
    )
    api.c.post(f"{API}/books/{book_id}/enrich", json={"lookup": False})
    worker.drain()
    b = book(api, book_id)
    assert (b["title"], b["author"], b["language"]) == (
        "Ziemia obiecana",
        "Władysław Reymont",
        "pl",
    )
    assert b["metadata_sources"]["title"] == "ai"
    prompt = fake.clients["text"].calls[0][1]["content"]
    assert "zo_reymont_final.txt" in prompt


def test_bulk_find_metadata(api: Api, worker: Worker, net: Net, tmp_path: Any) -> None:
    lib = api.library("Domowa")
    ids = [
        api.add_book(lib["id"], f"Lalka {i}.epub", epub_bytes(tmp_path, title=f"Lalka {i}"))
        for i in range(2)
    ]
    worker.drain()
    r = api.bulk(lib["id"], book_ids=ids, action="enrich")
    assert r.status_code == 200 and r.json()["affected"] == ids
    again = api.bulk(lib["id"], book_ids=ids, action="enrich").json()
    assert again["affected"] == [] and len(again["skipped"]) == 2
    assert worker.drain() == 2


def test_deleted_book_fails_its_job_cleanly(api: Api, worker: Worker, tmp_path: Any) -> None:
    a, b_lib = api.library("A"), api.library("B")
    data = epub_bytes(tmp_path)
    book_a = api.add_book(a["id"], "Lalka.epub", data)
    api.add_book(b_lib["id"], "Lalka.epub", data)
    job = api.c.post(f"{API}/books/{book_a}/enrich", json={"lookup": False}).json()
    api.c.delete(f"{API}/books/{book_a}")
    worker.drain()
    assert job_detail(api, job["id"])["error_message"] == "The book was deleted"


def test_epub_zip_is_still_valid_after_two_writebacks(
    api: Api, app: FastAPI, worker: Worker, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path))
    worker.drain()
    for title in ("Żółw", "Łabędź"):
        api.c.patch(f"{API}/books/{book_id}", json={"title": title})
        worker.drain()
    b = book(api, book_id)
    path = app.state.storage.asset_dir(b["asset"]["original_sha256"]) / "book.epub"
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
    assert epub_meta(app, b).meta.title == "Łabędź"
    assert b["asset"]["epub_size_bytes"] == path.stat().st_size


def test_title_match_without_isbn_leaves_edition_fields(
    api: Api, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(
        lib["id"], "Prus, Bolesław - Lalka.epub", epub_bytes(tmp_path, title=None)
    )
    worker.drain()
    job = api.c.post(f"{API}/books/{book_id}/enrich", json={"auto_apply": True}).json()
    worker.drain()
    assert job_detail(api, job["id"])["result"]["applied"] == "bn"
    b = book(api, book_id)
    # Same title and author, but which edition is unknown: no ISBN, publisher or year.
    assert b["isbn"] is None and b["publisher"] is None and b["published_year"] is None
    assert b["description"] == "Powieść o Stanisławie Wokulskim."
    assert b["has_cover"]  # a cover is still better than none


def test_single_book_lookup_applies_only_its_own_isbn(
    api: Api, app: FastAPI, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path))
    worker.drain()
    # "Search again" by a typed ISBN: the record matches the query, not the book. Nothing applied.
    job = api.c.post(
        f"{API}/books/{book_id}/enrich", json={"query": "830602432X", "apply_isbn_match": True}
    ).json()
    worker.drain()
    assert job_detail(api, job["id"])["result"]["applied"] is None
    assert book(api, book_id)["publisher"] is None

    api.c.patch(f"{API}/books/{book_id}", json={"isbn": "83-06-02432-X"})
    job = api.c.post(f"{API}/books/{book_id}/enrich", json={"apply_isbn_match": True}).json()
    worker.drain()
    result = job_detail(api, job["id"])["result"]
    assert result["applied"] == "bn" and result["applied_label"] == "Biblioteka Narodowa"
    assert "publisher" in result["applied_fields"] and "cover" in result["applied_fields"]
    b = book(api, book_id)
    assert b["publisher"] == "Państwowy Instytut Wydawniczy" and b["published_year"] == 1975
    assert b["isbn"] == "83-06-02432-X"  # typed by the operator: kept as typed
    assert epub_meta(app, b).meta.publisher == "Państwowy Instytut Wydawniczy"


def test_single_book_lookup_without_isbn_only_lists(
    api: Api, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Prus - Lalka.epub", epub_bytes(tmp_path, title=None))
    worker.drain()
    job = api.c.post(f"{API}/books/{book_id}/enrich", json={"apply_isbn_match": True}).json()
    worker.drain()
    result = job_detail(api, job["id"])["result"]
    assert result["applied"] is None and result["candidates"]
    assert book(api, book_id)["description"] is None


def test_repeat_lookup_does_not_reinstall_the_same_cover(
    api: Api, worker: Worker, net: Net, tmp_path: Any
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Lalka.epub", epub_bytes(tmp_path), isbn="830602432X")
    worker.drain()
    first = api.c.post(f"{API}/books/{book_id}/enrich", json={"apply_isbn_match": True}).json()
    worker.drain()
    assert "cover" in job_detail(api, first["id"])["result"]["applied_fields"]
    second = api.c.post(f"{API}/books/{book_id}/enrich", json={"apply_isbn_match": True}).json()
    worker.drain()
    done = job_detail(api, second["id"])
    assert done["result"]["applied_fields"] == []
    assert (
        "same cover as before" in done["log_text"] and "book.epub updated" not in done["log_text"]
    )
