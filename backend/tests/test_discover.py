"""Discover (SPEC §3.10): catalogue sync, local search, fetch into a library, Gutenberg mirror."""

import gzip
import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Book, DiscoverSource, Job, utcnow
from app.services.discover import catalog
from app.services.discover.base import eu_note
from app.services.discover.sources.gutenberg import normalize_mirror, parse_authors
from app.services.metadata.http import FetchError, PoliteClient, check_public_host
from app.services.worker import Worker
from tests.books import image_bytes
from tests.conftest import API, Api, use_transport
from tests.epubs import make_epub

FIXTURES = Path(__file__).parent / "fixtures" / "discover"
WL_LIST = (FIXTURES / "wolnelektury_parent_books.json").read_bytes()
WL_LALKA = (FIXTURES / "wolnelektury_lalka.json").read_bytes()
PG_CSV = gzip.compress((FIXTURES / "pg_catalog.csv").read_bytes())

Handler = Callable[[httpx.Request], httpx.Response]


_EPUBS: dict[str, bytes] = {}


def epub_bytes(tmp_path: Path, title: str = "Lalka") -> bytes:
    """Same title, same bytes: zip entries carry a timestamp, and dedupe needs equal hashes."""
    if title in _EPUBS:
        return _EPUBS[title]
    path = make_epub(
        tmp_path / f"{title}.epub",
        {
            "c1.xhtml": "<html><body><p>Wokulski stał w sklepie. Zażółć gęślą jaźń.</p>"
            "</body></html>",
        },
        title=title,
        language="pl",
    )
    return _EPUBS.setdefault(title, path.read_bytes())


class Site:
    """A fake internet for Discover: routes by full URL, records what was asked."""

    def __init__(self, routes: dict[str, Handler | httpx.Response]) -> None:
        self.routes = routes
        self.seen: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        url = str(request.url)
        route = self.routes.get(url)
        if route is None:
            return httpx.Response(404, text="not found")
        return route(request) if callable(route) else route

    def urls(self) -> list[str]:
        return [str(r.url) for r in self.seen]


def lanes(app: FastAPI) -> tuple[Worker, Worker]:
    return app.state.worker, app.state.fetch_worker


def wl_site(tmp_path: Path, **extra: Handler | httpx.Response) -> Site:
    return Site(
        {
            "https://wolnelektury.pl/api/parent_books/": httpx.Response(200, content=WL_LIST),
            "https://wolnelektury.pl/api/books/lalka/": httpx.Response(200, content=WL_LALKA),
            "https://wolnelektury.pl/media/book/epub/lalka.epub": httpx.Response(
                200, content=epub_bytes(tmp_path)
            ),
            "https://wolnelektury.pl/media/book/cover/lalka.jpg": httpx.Response(
                200, content=image_bytes(), headers={"content-type": "image/jpeg"}
            ),
            **extra,
        }
    )


def sync(client: TestClient, app: FastAPI, name: str) -> dict[str, Any]:
    r = client.post(f"{API}/discover/sources/{name}/sync")
    assert r.status_code == 202, r.text
    app.state.fetch_worker.drain()
    return next(s for s in client.get(f"{API}/discover/sources").json() if s["name"] == name)


def search(client: TestClient, q: str, **params: Any) -> dict[str, Any]:
    r = client.get(f"{API}/discover/search", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return r.json()


def last_job(app: FastAPI, job_type: str) -> Job:
    with app.state.db.sessionmaker() as s:
        job = s.scalar(select(Job).where(Job.type == job_type).order_by(Job.id.desc()))
        assert job is not None
        return job


# --- Catalogues ----------------------------------------------------------------------------


def test_builtin_sources_are_listed(client: TestClient) -> None:
    sources = client.get(f"{API}/discover/sources").json()
    assert [(s["name"], s["enabled"], s["entry_count"]) for s in sources] == [
        ("wolnelektury", True, 0),
        ("gutenberg", True, 0),
        ("opds-ebooksgratuits", False, 0),  # a default OPDS catalogue, off until turned on
    ]


def test_wolne_lektury_sync_and_folded_search(
    app: FastAPI, client: TestClient, tmp_path: Path
) -> None:
    site = wl_site(tmp_path)
    use_transport(app, httpx.MockTransport(site))
    src = sync(client, app, "wolnelektury")
    assert src["entry_count"] == 7 and src["last_error"] is None and src["synced_at"]

    # Diacritics fold both ways, every word prefix-matches, authors count.
    page = search(client, "zeromski przedwio")
    assert [i["title"] for i in page["items"]] == ["Przedwiośnie"]
    item = page["items"][0]
    assert item["author"] == "Stefan Żeromski"
    assert item["language"] == "pl"
    assert item["formats"][0] == "epub"
    assert item["url"] == "https://wolnelektury.pl/katalog/lektura/przedwiosnie/"
    assert item["cover_url"] == "https://wolnelektury.pl/media/book/cover/przedwiosnie.jpg"
    assert item["eu_note"] is False
    assert search(client, "Żeromski")["total"] == 2  # Przedwiośnie and Ludzie bezdomni
    assert search(client, "pan tadeusz")["items"][0]["author"] == "Adam Mickiewicz"
    assert search(client, "   ")["total"] == 7
    assert search(client, "???")["total"] == 0
    assert "gutenberg" in page["pending_sources"]

    # An unchanged catalogue (same bytes) is recognised and not rewritten.
    sync(client, app, "wolnelektury")
    assert json.loads(last_job(app, "catalog_sync").result_json or "{}")["changed"] is False


def test_sync_drops_removed_entries_and_keeps_index_on_failure(
    app: FastAPI, client: TestClient, tmp_path: Path
) -> None:
    site = wl_site(tmp_path)
    use_transport(app, httpx.MockTransport(site))
    sync(client, app, "wolnelektury")

    smaller = [e for e in json.loads(WL_LIST) if e["slug"] != "przedwiosnie"]
    site.routes["https://wolnelektury.pl/api/parent_books/"] = httpx.Response(
        200, content=json.dumps(smaller).encode()
    )
    assert sync(client, app, "wolnelektury")["entry_count"] == 6
    assert search(client, "przedwiosnie")["total"] == 0
    assert search(client, "lalka")["total"] == 1

    site.routes["https://wolnelektury.pl/api/parent_books/"] = httpx.Response(503)
    src = sync(client, app, "wolnelektury")
    assert "unavailable" in src["last_error"]
    assert last_job(app, "catalog_sync").status == "failed"
    assert src["entry_count"] == 6 and search(client, "lalka")["total"] == 1


def test_gutenberg_sync_parses_catalogue_and_uses_conditional_requests(
    app: FastAPI, client: TestClient
) -> None:
    url = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz"

    def catalogue(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=PG_CSV, headers={"ETag": '"v1"'})

    site = Site({url: catalogue})
    use_transport(app, httpx.MockTransport(site))
    src = sync(client, app, "gutenberg")
    assert src["entry_count"] == 6  # the Sound entry is skipped

    pride = search(client, "pride prejudice")["items"][0]
    assert pride["author"] == "Jane Austen"
    assert pride["author_death_year"] == 1817
    assert pride["eu_note"] is False
    assert pride["formats"] == ["epub", "txt"]
    assert pride["url"] == "https://www.gutenberg.org/ebooks/1342"
    assert pride["license"] == "Public domain in the USA"

    frank = search(client, "frankenstein")["items"][0]
    assert frank["title"] == "Frankenstein; Or, The Modern Prometheus"
    republic = search(client, "republic")["items"][0]
    assert republic["author"] == "Plato" and republic["author_death_year"] == -347
    # Translators are not the author; an unknown death year may still be protected in the EU.
    tales = search(client, "old tales")["items"][0]
    assert tales["title"] == "A Modern Translation of Old Tales"
    assert tales["author"] == "Various" and tales["eu_note"] is True
    # Language filter.
    assert [i["source_id"] for i in search(client, "lalka", language="pl")["items"]] == ["27062"]
    assert search(client, "lalka", language="en")["total"] == 0

    sync(client, app, "gutenberg")
    assert site.seen[-1].headers["if-none-match"] == '"v1"'
    assert json.loads(last_job(app, "catalog_sync").result_json or "{}")["changed"] is False


def test_gutenberg_author_parsing() -> None:
    assert parse_authors("Austen, Jane, 1775-1817") == ("Jane Austen", 1817)
    assert parse_authors("Brock, C. E. (Charles Edmund), 1870-1938 [Illustrator]") == (
        "Charles Edmund Brock",
        1938,
    )
    assert parse_authors("Twain, Mark, 1835-1910; Warner, Charles Dudley, 1829-1900") == (
        "Mark Twain, Charles Dudley Warner",
        1910,
    )
    assert parse_authors("Chaucer, Geoffrey, approximately 1340-1400") == ("Geoffrey Chaucer", 1400)
    assert parse_authors("Smith, John, 1888-") == ("John Smith", None)
    assert parse_authors("") == (None, None)


def test_eu_note_follows_life_plus_seventy() -> None:
    class E:
        source = "gutenberg"
        author_death_year: int | None = 1955

    entry: Any = E()
    assert eu_note(entry, 2026) is False  # free since 1 January 2026
    entry.author_death_year = 1956
    assert eu_note(entry, 2026) is True
    entry.author_death_year = None
    assert eu_note(entry, 2026) is True
    entry.source = "wolnelektury"
    assert eu_note(entry, 2026) is False


def test_disabled_sources_are_not_searched_and_enabling_queues_a_sync(
    app: FastAPI, client: TestClient, tmp_path: Path
) -> None:
    use_transport(app, httpx.MockTransport(wl_site(tmp_path)))
    sync(client, app, "wolnelektury")
    r = client.patch(f"{API}/discover/sources/wolnelektury", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert search(client, "lalka")["total"] == 0

    # Gutenberg was never synced: turning it back on queues its first sync.
    client.patch(f"{API}/discover/sources/gutenberg", json={"enabled": False})
    r = client.patch(f"{API}/discover/sources/gutenberg", json={"enabled": True})
    assert r.json()["syncing"] is True
    assert client.post(f"{API}/discover/sources/gutenberg/sync").status_code == 409


def test_scheduler_queues_due_sources_once(app: FastAPI, client: TestClient) -> None:
    db, fetch_worker = app.state.db, app.state.fetch_worker
    week = timedelta(days=7)
    assert catalog.schedule_due(db, fetch_worker, week) == 2
    assert catalog.schedule_due(db, fetch_worker, week) == 0  # already queued
    with db.sessionmaker() as s:
        for job in s.scalars(select(Job).where(Job.type == "catalog_sync")):
            job.status = "failed"
        s.commit()
    assert catalog.schedule_due(db, fetch_worker, week) == 0  # tried recently
    with db.sessionmaker() as s:
        for job in s.scalars(select(Job).where(Job.type == "catalog_sync")):
            job.created_at = utcnow() - timedelta(hours=7)
        source = s.get(DiscoverSource, "wolnelektury")
        assert source is not None
        source.synced_at = utcnow() - timedelta(days=1)
        s.commit()
    assert catalog.schedule_due(db, fetch_worker, week) == 1  # only gutenberg is due


# --- Fetch ---------------------------------------------------------------------------------


def test_fetch_adds_the_book_with_catalogue_metadata(
    app: FastAPI, client: TestClient, api: Api, tmp_path: Path
) -> None:
    app.state.fetch_handler.settings.enrich_on_upload = True
    site = wl_site(tmp_path)
    use_transport(app, httpx.MockTransport(site))
    sync(client, app, "wolnelektury")
    lib = api.library("Klasyka")
    folder = api.folder(lib["id"], "Pozytywizm")
    item = search(client, "lalka", library_id=lib["id"])["items"][0]
    assert item["in_library_book_id"] is None

    r = client.post(
        f"{API}/discover/fetch",
        json={"library_id": lib["id"], "entry_id": item["id"], "folder_id": folder["id"]},
    )
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["type"] == "fetch" and job["title"] == "Lalka" and job["format"] == "epub"
    main, fetch_worker = lanes(app)
    assert main.drain() == 0  # the download is not in the main lane
    fetch_worker.drain()

    job = client.get(f"{API}/jobs/{job['id']}").json()
    assert job["status"] == "succeeded", job["log_text"]
    assert job["result"]["status"] == "added"
    assert job["result"]["downloaded_from"] == "wolnelektury.pl"
    book = client.get(f"{API}/books/{job['result']['book_id']}").json()
    assert book["title"] == "Lalka" and book["author"] == "Bolesław Prus"
    assert book["metadata_sources"]["title"] == "provider:wolnelektury"
    assert book["folder_path"][-1]["id"] == folder["id"]
    assert book["source"] == {
        "ref": "wolnelektury:lalka",
        "label": "Wolne Lektury",
        "url": "https://wolnelektury.pl/katalog/lektura/lalka/",
    }
    assert book["asset"]["cover_source"] == "provider:wolnelektury"
    assert book["asset"]["original_format"] == "epub"
    assert job["book_id"] == book["id"]

    # Conversion and metadata (no external lookup) are queued in the main lane.
    queued = {j.type: j for j in _jobs(app, "queued")}
    assert set(queued) == {"convert", "enrich"}
    assert json.loads(queued["enrich"].payload_json)["lookup"] is False

    assert (
        search(client, "lalka", library_id=lib["id"])["items"][0]["in_library_book_id"]
        == (book["id"])
    )
    again = client.post(
        f"{API}/discover/fetch", json={"library_id": lib["id"], "entry_id": item["id"]}
    )
    assert again.status_code == 409


def test_fetch_reuses_an_existing_asset_and_matches_uploads(
    app: FastAPI, client: TestClient, api: Api, tmp_path: Path
) -> None:
    site = wl_site(tmp_path)
    use_transport(app, httpx.MockTransport(site))
    sync(client, app, "wolnelektury")
    a, b = api.library("A"), api.library("B")
    uploaded = api.add_book(a["id"], "Prus - Lalka.epub", epub_bytes(tmp_path))
    # An uploaded copy counts as "in library" by title and author.
    item = search(client, "lalka", library_id=a["id"])["items"][0]
    assert item["in_library_book_id"] == uploaded

    client.post(f"{API}/discover/fetch", json={"library_id": b["id"], "entry_id": item["id"]})
    app.state.fetch_worker.drain()
    result = json.loads(last_job(app, "fetch").result_json or "{}")
    with app.state.db.sessionmaker() as s:
        books = {x.library_id: x for x in s.scalars(select(Book))}
    assert books[a["id"]].asset_id == books[b["id"]].asset_id
    assert result["book_id"] == books[b["id"]].id

    # Fetching into a library that already has the file (uploaded) is skipped.
    client.post(f"{API}/discover/fetch", json={"library_id": a["id"], "entry_id": item["id"]})
    app.state.fetch_worker.drain()
    result = json.loads(last_job(app, "fetch").result_json or "{}")
    assert result["status"] == "skipped" and result["existing_book_id"] == uploaded


def test_fetch_validation(app: FastAPI, client: TestClient, api: Api, tmp_path: Path) -> None:
    use_transport(app, httpx.MockTransport(wl_site(tmp_path)))
    sync(client, app, "wolnelektury")
    lib = api.library("L")
    item = search(client, "lalka")["items"][0]

    def post(**body: Any) -> httpx.Response:
        return client.post(
            f"{API}/discover/fetch", json={"library_id": lib["id"], "entry_id": item["id"], **body}
        )

    assert post(format="docx").status_code == 422
    assert post(library_id=999).status_code == 404
    assert post(entry_id=999).status_code == 404
    assert post(folder_id=999).status_code == 422
    assert post().status_code == 202
    assert post().status_code == 409  # already queued
    client.patch(f"{API}/discover/sources/wolnelektury", json={"enabled": False})
    assert post(format="mobi").status_code == 422


def test_fetch_failure_is_reported(
    app: FastAPI, client: TestClient, api: Api, tmp_path: Path
) -> None:
    site = wl_site(tmp_path)
    use_transport(app, httpx.MockTransport(site))
    sync(client, app, "wolnelektury")
    lib = api.library("L")
    item = search(client, "lalka")["items"][0]
    # A landing page instead of the book is not accepted.
    site.routes["https://wolnelektury.pl/media/book/epub/lalka.epub"] = httpx.Response(
        200, text="<!DOCTYPE html><html><body>Maintenance</body></html>"
    )
    r = client.post(f"{API}/discover/fetch", json={"library_id": lib["id"], "entry_id": item["id"]})
    app.state.fetch_worker.drain()
    job = client.get(f"{API}/jobs/{r.json()['id']}").json()
    assert job["status"] == "failed"
    assert "not a EPUB file" in job["error_message"]
    assert api.books(lib["id"]) == []
    # Retry and cancel find the fetch lane.
    assert client.post(f"{API}/jobs/{job['id']}/retry").json()["status"] == "queued"
    assert client.post(f"{API}/jobs/{job['id']}/cancel").json()["status"] == "cancelled"


# --- Gutenberg mirror ----------------------------------------------------------------------


def test_mirror_setting_is_validated(client: TestClient) -> None:
    def patch(value: str | None) -> httpx.Response:
        return client.patch(f"{API}/discover/sources/gutenberg", json={"mirror_url": value})

    r = patch(" https://mirror.example.org/gutenberg/ ")
    assert r.status_code == 200 and r.json()["mirror_url"] == "https://mirror.example.org/gutenberg"
    assert patch("ftp://mirror.example.org").status_code == 422
    assert patch("https://mirror.example.org/?x=1").status_code == 422
    assert patch("").json()["mirror_url"] is None
    r = client.patch(f"{API}/discover/sources/wolnelektury", json={"mirror_url": "https://x.org"})
    assert r.status_code == 422
    assert normalize_mirror(None) is None


def test_downloads_try_the_mirror_then_the_main_site(
    app: FastAPI, client: TestClient, api: Api, tmp_path: Path
) -> None:
    main = "https://www.gutenberg.org"
    mirror = "https://mirror.example.org/pg"
    book = epub_bytes(tmp_path, "Pride and Prejudice")
    site = Site(
        {
            f"{main}/cache/epub/feeds/pg_catalog.csv.gz": httpx.Response(200, content=PG_CSV),
            f"{main}/cache/epub/1342/pg1342-images-3.epub": httpx.Response(200, content=book),
            f"{main}/cache/epub/1342/pg1342.cover.medium.jpg": httpx.Response(
                200, content=image_bytes(), headers={"content-type": "image/jpeg"}
            ),
        }
    )
    use_transport(app, httpx.MockTransport(site))
    sync(client, app, "gutenberg")
    client.patch(f"{API}/discover/sources/gutenberg", json={"mirror_url": mirror})
    lib = api.library("L")
    item = search(client, "pride")["items"][0]

    client.post(f"{API}/discover/fetch", json={"library_id": lib["id"], "entry_id": item["id"]})
    app.state.fetch_worker.drain()
    job = last_job(app, "fetch")
    assert job.status == "succeeded", job.log_text
    downloads = [u for u in site.urls() if u.endswith(".epub")]
    assert downloads == [
        f"{mirror}/cache/epub/1342/pg1342-images-3.epub",
        f"{mirror}/cache/epub/1342/pg1342-images.epub",
        f"{mirror}/cache/epub/1342/pg1342.epub",
        f"{main}/cache/epub/1342/pg1342-images-3.epub",
    ]
    assert json.loads(job.result_json or "{}")["downloaded_from"] == "www.gutenberg.org"

    # With the mirror serving the file, the main site is not asked.
    site.routes[f"{mirror}/cache/epub/84/pg84-images-3.epub"] = httpx.Response(200, content=book)
    site.seen.clear()
    frank = search(client, "frankenstein")["items"][0]
    client.post(
        f"{API}/discover/fetch",
        json={"library_id": api.library("M")["id"], "entry_id": frank["id"]},
    )
    app.state.fetch_worker.drain()
    assert [u for u in site.urls() if u.endswith(".epub")] == [
        f"{mirror}/cache/epub/84/pg84-images-3.epub"
    ]
    # The catalogue never comes from the mirror.
    sync(client, app, "gutenberg")
    assert site.urls()[-1] == f"{main}/cache/epub/feeds/pg_catalog.csv.gz"


# --- HTTP guards ---------------------------------------------------------------------------


def test_download_guards(app: FastAPI, client: TestClient, tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/big":
            return httpx.Response(200, content=b"x" * (2 * 1024 * 1024))
        if request.url.path == "/hop":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})
        return httpx.Response(200, content=b"ok")

    http = PoliteClient(
        app.state.db,
        transport=httpx.MockTransport(handler),
        sleep=lambda _s: None,
        check_host=lambda url: check_public_host(url) if "127.0.0.1" in url else None,
    )
    dest = tmp_path / "out"
    with pytest.raises(FetchError, match="larger than 1 MB"):
        http.download("t", "https://example.org/big", dest, max_bytes=1024 * 1024)
    assert not dest.exists()
    with pytest.raises(FetchError, match="private network"):
        http.download("t", "https://example.org/hop", dest, max_bytes=1024)
    assert http.download("t", "https://example.org/ok", dest, max_bytes=1024).size == 2


def test_lanes_recover_only_their_own_jobs(app: FastAPI, client: TestClient) -> None:
    with app.state.db.sessionmaker() as s:
        for job_type in ("fetch", "convert"):
            s.add(Job(type=job_type, status="running", payload_json="{}", attempts=1))
        s.commit()
    app.state.fetch_worker.recover()
    assert {(j.type, j.status) for j in _jobs(app)} == {("fetch", "queued"), ("convert", "running")}


def _jobs(app: FastAPI, status: str | None = None) -> list[Job]:
    with app.state.db.sessionmaker() as s:
        stmt = select(Job)
        if status:
            stmt = stmt.where(Job.status == status)
        return list(s.scalars(stmt))


def test_ranking_prefers_whole_words_and_authors(app: FastAPI, client: TestClient) -> None:
    from app.services.discover.base import Entry

    catalog.store(
        app.state.db,
        "wolnelektury",
        [
            Entry("a", "Pan Tadeusz", "Adam Mickiewicz"),
            Entry("b", "Kłopoty pani Doroty", "Tadeusz Borowski"),
            Entry(
                "c",
                '„Ogniem i mieczem", powieść z dawnych lat Henryka Sienkiewicza',
                "Bolesław Prus",
            ),
            Entry("d", "Latarnik", "Henryk Sienkiewicz"),
        ],
    )
    with app.state.db.sessionmaker() as s:
        source = s.get(DiscoverSource, "wolnelektury")
        assert source is not None
        source.synced_at = utcnow()
        s.commit()
    assert [i["source_id"] for i in search(client, "pan tadeusz")["items"]] == ["a", "b"]
    assert search(client, "sienkiewicz")["items"][0]["source_id"] == "d"


def test_browse_default_sorting_and_interleaving(app: FastAPI, client: TestClient) -> None:
    from app.services.discover.base import Entry

    catalog.store(
        app.state.db,
        "gutenberg",
        [
            Entry(
                "70000",
                "A Late Pamphlet",
                "Someone",
                language="en",
                cover_url="https://x/7.jpg",
                subjects="Misc",
            ),
            Entry(
                "11",
                "Alice's Adventures in Wonderland",
                "Lewis Carroll",
                language="en",
                cover_url="https://x/11.jpg",
                subjects="Fiction",
            ),
            Entry(
                "84",
                "Frankenstein",
                "Mary Shelley",
                language="en",
                cover_url="https://x/84.jpg",
                subjects="Fiction",
            ),
            Entry(
                "1",
                "Anonymous Charter",
                None,
                language="en",
                cover_url="https://x/1.jpg",
                subjects="History",
            ),
        ],
    )
    catalog.store(
        app.state.db,
        "wolnelektury",
        [
            Entry(
                "lalka",
                "Lalka",
                "Bolesław Prus",
                language="pl",
                cover_url="https://x/l.jpg",
                subjects="Powieść",
            ),
            Entry(
                "antek",
                "Antek",
                "Bolesław Prus",
                language="pl",
                cover_url="https://x/a.jpg",
                subjects="Nowela",
            ),
            Entry("stub", "A Bare Stub", None, language="pl"),
        ],
    )
    with app.state.db.sessionmaker() as s:
        for name in ("gutenberg", "wolnelektury"):
            source = s.get(DiscoverSource, name)
            assert source is not None
            source.synced_at = utcnow()
        s.commit()

    page = search(client, "")
    assert page["total"] == 7
    # Interleaved round-robin across enabled sources; authored + covered + described entries first,
    # with classic low Gutenberg IDs ahead of high ones and anonymous stubs at the end.
    assert [(i["source"], i["source_id"]) for i in page["items"]] == [
        ("gutenberg", "11"),
        ("wolnelektury", "antek"),
        ("gutenberg", "84"),
        ("wolnelektury", "lalka"),
        ("gutenberg", "70000"),
        ("wolnelektury", "stub"),
        ("gutenberg", "1"),
    ]

    # Language filter and pagination work in browse mode.
    pl = search(client, "", language="pl", limit=2, offset=0)
    assert pl["total"] == 3
    assert [i["source_id"] for i in pl["items"]] == ["antek", "lalka"]
    pl_next = search(client, "", language="pl", limit=2, offset=2)
    assert [i["source_id"] for i in pl_next["items"]] == ["stub"]
