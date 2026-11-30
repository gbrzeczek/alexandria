"""Discover OPDS catalogues (SPEC §3.10): crawl, navigation, free-only links, add/remove, fetch."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from lxml import etree

from app.services.discover.sources import opds
from tests.conftest import API, Api, use_transport
from tests.test_discover import Site, epub_bytes, last_job, search, sync

FIXTURES = Path(__file__).parent / "fixtures" / "discover"
ELG = "https://www.ebooksgratuits.com/opds"
ELG_SOURCE = "opds-ebooksgratuits"


def fixture(name: str) -> httpx.Response:
    return httpx.Response(
        200,
        content=(FIXTURES / name).read_bytes(),
        headers={"content-type": "application/atom+xml"},
    )


def elg_site(tmp_path: Path) -> Site:
    return Site(
        {
            f"{ELG}/index.php": fixture("opds_elg_root.xml"),
            f"{ELG}/feed.php": fixture("opds_elg_page0.xml"),
            f"{ELG}/feed.php?page=1": fixture("opds_elg_last.xml"),
            "https://www.ebooksgratuits.com/newsendbook.php?id=3538&format=epub": httpx.Response(
                302, headers={"location": "./epub/ibsen_peer_gynt.epub"}
            ),
            "https://www.ebooksgratuits.com/epub/ibsen_peer_gynt.epub": httpx.Response(
                200, content=epub_bytes(tmp_path, "Peer Gynt")
            ),
        }
    )


def entry_xml(links: str, extra: str = "") -> etree._Element:
    return etree.fromstring(
        f"""<entry xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/"
            xmlns:dcterms="http://purl.org/dc/terms/">
          <id>urn:uuid:1</id><title>Książka</title>
          <author><name>Prus, Bolesław</name></author>
          {extra}{links}
        </entry>"""
    )


def test_default_catalogue_is_listed_but_off(client: TestClient) -> None:
    src = next(s for s in client.get(f"{API}/discover/sources").json() if s["name"] == ELG_SOURCE)
    assert src["kind"] == "opds" and src["enabled"] is False and src["removable"] is True
    assert src["url"] == f"{ELG}/feed.php"


def test_opds_sync_walks_pages_and_parses_entries(
    app: FastAPI, client: TestClient, tmp_path: Path
) -> None:
    site = elg_site(tmp_path)
    use_transport(app, httpx.MockTransport(site))
    r = client.patch(f"{API}/discover/sources/{ELG_SOURCE}", json={"enabled": True})
    assert r.json()["syncing"] is True  # first enable queues the sync
    app.state.fetch_worker.drain()
    src = next(s for s in client.get(f"{API}/discover/sources").json() if s["name"] == ELG_SOURCE)
    # 6 of 7: "La Suggestibilité" has no download link in the real feed.
    assert src["entry_count"] == 6 and src["partial"] is False and src["last_error"] is None
    assert [u for u in site.urls() if "feed.php" in u] == [
        f"{ELG}/feed.php",
        f"{ELG}/feed.php?page=1",
    ]

    item = search(client, "ibsen")["items"][0]
    assert item["title"] == "Peer Gynt" and item["author"] == "Henrik Ibsen"
    assert item["language"] == "fr"
    assert item["formats"] == ["epub", "mobi", "pdf"]
    assert item["license"] == "Public-domain texts; free for non-commercial use"
    assert item["url"] == "https://www.ebooksgratuits.com/details.php?book=3538"
    assert item["source_label"] == "Ebooks libres et gratuits"
    assert search(client, "napoleon bonaparte")["total"] == 2  # from the second page

    # Same pages again: recognised as unchanged.
    sync(client, app, ELG_SOURCE)
    assert '"changed": false' in (last_job(app, "catalog_sync").result_json or "")


def test_navigation_feed_leads_to_the_book_list(
    app: FastAPI, client: TestClient, tmp_path: Path
) -> None:
    use_transport(app, httpx.MockTransport(elg_site(tmp_path)))
    r = client.post(f"{API}/discover/sources", json={"url": f"{ELG}/index.php", "label": "ELG"})
    assert r.status_code == 201, r.text
    name = r.json()["name"]
    assert name == "opds-www-ebooksgratuits-com" and r.json()["syncing"] is True
    app.state.fetch_worker.drain()
    job = last_job(app, "catalog_sync")
    assert job.status == "succeeded", job.log_text
    assert "Dernières parutions" in job.log_text
    src = next(s for s in client.get(f"{API}/discover/sources").json() if s["name"] == name)
    assert src["entry_count"] == 6


def test_large_catalogues_are_indexed_in_part(
    app: FastAPI, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(opds, "MAX_PAGES", 1)
    use_transport(app, httpx.MockTransport(elg_site(tmp_path)))
    client.patch(f"{API}/discover/sources/{ELG_SOURCE}", json={"enabled": True})
    app.state.fetch_worker.drain()
    src = next(s for s in client.get(f"{API}/discover/sources").json() if s["name"] == ELG_SOURCE)
    assert src["partial"] is True and src["entry_count"] == 4


def test_not_a_catalogue_fails_the_sync(app: FastAPI, client: TestClient) -> None:
    site = Site(
        {"https://example.org/books": httpx.Response(200, text="<html><body>Hi</body></html>")}
    )
    use_transport(app, httpx.MockTransport(site))
    r = client.post(f"{API}/discover/sources", json={"url": "https://example.org/books"})
    app.state.fetch_worker.drain()
    src = next(
        s for s in client.get(f"{API}/discover/sources").json() if s["name"] == r.json()["name"]
    )
    assert "not an OPDS catalogue" in src["last_error"]
    assert src["entry_count"] == 0


def test_add_and_remove_validation(app: FastAPI, client: TestClient, tmp_path: Path) -> None:
    use_transport(app, httpx.MockTransport(elg_site(tmp_path)))

    def add(url: str) -> httpx.Response:
        return client.post(f"{API}/discover/sources", json={"url": url})

    assert add("ftp://example.org/opds").status_code == 422
    assert add("https://user:secret@example.org/opds").status_code == 422
    assert add(f"{ELG}/feed.php").status_code == 409  # the default catalogue already has it
    assert client.delete(f"{API}/discover/sources/gutenberg").status_code == 422
    assert client.delete(f"{API}/discover/sources/nope").status_code == 404

    client.patch(f"{API}/discover/sources/{ELG_SOURCE}", json={"enabled": True})
    assert client.delete(f"{API}/discover/sources/{ELG_SOURCE}").status_code == 409  # syncing
    app.state.fetch_worker.drain()
    assert search(client, "ibsen")["total"] == 1
    assert client.delete(f"{API}/discover/sources/{ELG_SOURCE}").status_code == 204
    assert search(client, "ibsen")["total"] == 0
    assert ELG_SOURCE not in [s["name"] for s in client.get(f"{API}/discover/sources").json()]


def test_fetch_from_an_opds_catalogue(
    app: FastAPI, client: TestClient, api: Api, tmp_path: Path
) -> None:
    use_transport(app, httpx.MockTransport(elg_site(tmp_path)))
    client.patch(f"{API}/discover/sources/{ELG_SOURCE}", json={"enabled": True})
    app.state.fetch_worker.drain()
    lib = api.library("Français")
    item = search(client, "peer gynt")["items"][0]
    r = client.post(f"{API}/discover/fetch", json={"library_id": lib["id"], "entry_id": item["id"]})
    assert r.status_code == 202, r.text
    app.state.fetch_worker.drain()
    job: Any = client.get(f"{API}/jobs/{r.json()['id']}").json()
    assert job["status"] == "succeeded", job["log_text"]
    book = client.get(f"{API}/books/{job['result']['book_id']}").json()
    assert book["title"] == "Peer Gynt" and book["language"] == "fr"
    assert book["source"]["label"] == "Ebooks libres et gratuits"
    assert book["source"]["url"] == "https://www.ebooksgratuits.com/details.php?book=3538"


# --- Parsing details -----------------------------------------------------------------------


def test_open_access_links_rights_and_images() -> None:
    feed = etree.fromstring((FIXTURES / "opds_unglueit.xml").read_bytes())
    first = opds.parse_entry(feed.findall("a:entry", opds.NS)[0], "https://unglue.it/api/opds/")
    assert first is not None
    assert first.title == "War and Peace, Simplified Names Edition"
    assert first.author == "Leo Tolstoy" and first.language == "en" and first.year == 2022
    assert first.license == "CC BY-SA"
    assert first.formats == {"epub": "https://unglue.it/download_ebook/390958/?feed=opds"}
    assert first.cover_url and first.cover_url.startswith("https://files.unglue.it/")
    assert first.image_url and first.image_url != first.cover_url
    assert "Fiction" in (first.subjects or "")


def test_only_free_supported_files_count() -> None:
    base = "https://books.example.org/opds/feed"
    acq = "http://opds-spec.org/acquisition"
    epub = 'type="application/epub+zip"'
    buy = f'<link rel="{acq}/buy" {epub} href="/buy/1"/>'
    borrow = f'<link rel="{acq}/borrow" {epub} href="/b/1"/>'
    assert opds.parse_entry(entry_xml(buy + borrow), base) is None
    cbz = f'<link rel="{acq}" type="application/x-cbz" href="/f/1.cbz"/>'
    assert opds.parse_entry(entry_xml(cbz), base) is None

    free = (
        f'<link rel="{acq}" type="application/epub+zip; charset=x" href="../files/1.epub"/>'
        '<link rel="http://opds-spec.org/image/thumbnail" type="image/png" '
        'href="data:image/png;x"/>'
        '<link rel="alternate" type="text/html" href="/book/1"/>'
    )
    extra = (
        "<dc:identifier>urn:isbn:978-83-288-3538-2</dc:identifier>"
        "<dcterms:issued>1890-01-01</dcterms:issued><dc:language>pol</dc:language>"
    )
    e = opds.parse_entry(entry_xml(free, extra), base)
    assert e is not None
    assert e.formats == {"epub": "https://books.example.org/files/1.epub"}
    assert e.cover_url is None  # data: thumbnails are skipped
    assert e.detail_url == "https://books.example.org/book/1"
    assert (e.author, e.isbn, e.year, e.language) == ("Bolesław Prus", "9788328835382", 1890, "pl")


def test_navigation_target_prefers_the_full_list() -> None:
    root = etree.fromstring((FIXTURES / "opds_elg_root.xml").read_bytes())
    assert opds.navigation_target(root, f"{ELG}/index.php") == (
        f"{ELG}/feed.php",
        "Dernières parutions",
    )
    kind = "application/atom+xml;profile=opds-catalog;kind="
    nav = etree.fromstring(
        f"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>Authors</title><link type="{kind}navigation" href="a"/></entry>
          <entry><title>Popular</title>
            <link rel="http://opds-spec.org/sort/new" type="{kind}acquisition" href="n"/></entry>
        </feed>"""
    )
    assert opds.navigation_target(nav, "https://x.org/opds/") == ("https://x.org/opds/n", "Popular")
