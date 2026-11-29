"""Providers parse their (mocked) responses; the HTTP layer caches, rate-limits and degrades."""

import json
from collections.abc import Callable
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.metadata.http import FetchError, PoliteClient, ProviderUnavailable
from app.services.metadata.providers import PROVIDERS, Query
from app.services.metadata.providers import lubimyczytac as lc
from app.services.metadata.scoring import confident, rank_candidates
from tests.conftest import use_transport

BN_LALKA = {
    "nextPage": "",
    "bibs": [
        {
            "id": 1004401,
            "deleted": False,
            "language": "polski",
            "isbnIssn": "830602432X",
            "author": "Prus, Bolesław (1847-1912)",
            "title": "Lalka /",
            "publisher": "Państwowy Instytut Wydawniczy,",
            "placeOfPublication": "Warszawa : Polska",
            "publicationYear": "1975",
            "marc": {
                "leader": "-----nam",
                "fields": [
                    {"001": "b0000001004401"},
                    {"020": {"ind1": " ", "ind2": " ", "subfields": [{"a": "83-06-02432-X"}]}},
                    {
                        "100": {
                            "ind1": "1",
                            "ind2": " ",
                            "subfields": [{"a": "Prus, Bolesław"}, {"d": "(1847-1912)."}],
                        }
                    },
                    {
                        "245": {
                            "ind1": "1",
                            "ind2": "0",
                            "subfields": [{"a": "Lalka /"}, {"c": "Bolesław Prus."}],
                        }
                    },
                    {
                        "260": {
                            "ind1": " ",
                            "ind2": " ",
                            "subfields": [
                                {"a": "Warszawa :"},
                                {"b": "Państwowy Instytut Wydawniczy,"},
                                {"c": "1975."},
                            ],
                        }
                    },
                    {
                        "490": {
                            "ind1": "0",
                            "ind2": " ",
                            "subfields": [
                                {"a": "Biblioteka Klasyki Polskiej i Obcej ;"},
                                {"v": "t. 12"},
                            ],
                        }
                    },
                    {
                        "520": {
                            "ind1": " ",
                            "ind2": " ",
                            "subfields": [{"a": "Powieść o Stanisławie Wokulskim."}],
                        }
                    },
                ],
            },
        },
        {"id": 2, "deleted": True, "title": "Usunięty"},
    ],
}

GOOGLE_DOLL = {
    "items": [
        {
            "id": "g1",
            "volumeInfo": {
                "title": "The Doll",
                "authors": ["Bolesław Prus"],
                "publisher": "NYRB Classics",
                "publishedDate": "2011-06-14",
                "description": "<p>A <b>great</b> novel.</p>",
                "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9781590174593"}],
                "language": "en",
                "imageLinks": {
                    "thumbnail": "http://books.google.com/books/content?id=g1&zoom=1&edge=curl"
                },
                "canonicalVolumeLink": "https://books.google.com/books/about/The_Doll.html?id=g1",
            },
        }
    ]
}

OPEN_LIBRARY = {
    "numFound": 1,
    "docs": [
        {
            "key": "/works/OL2852373W",
            "title": "Lalka",
            "author_name": ["Bolesław Prus"],
            "first_publish_year": 1890,
            "isbn": ["830602432X", "9781590174593"],
            "language": ["pol", "eng"],
            "cover_i": 912117,
            "publisher": ["PIW", "Greg"],
        }
    ],
}

LC_SEARCH = """<html><body>
<a href="/ksiazka/4801/lalka">Lalka</a><a href="/ksiazka/4801/lalka">Lalka</a>
<a href="https://lubimyczytac.pl/ksiazka/99/lalka-tom-2?x=1">Lalka t. 2</a>
<a href="/autor/1/boleslaw-prus">Prus</a></body></html>"""

LC_BOOK = """<html><head>
<meta property="og:image" content="https://s.lubimyczytac.pl/upload/books/4801/lalka-352x500.jpg"/>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Book","name":"Lalka",
"author":[{"@type":"Person","name":"Bolesław Prus"}],"isbn":"9788373271890","inLanguage":"polski",
"datePublished":"2016-03-01","publisher":{"@type":"Organization","name":"Greg"},
"description":"Najwybitniejsza powieść realizmu."}</script></head>
<body><a href="/cykl/123/lektury">Cykl: Lektury z opracowaniem (tom 7)</a></body></html>"""


def test_bn_parses_marc() -> None:
    from app.services.metadata.providers.bn import parse

    (c,) = parse(BN_LALKA)
    m = c.meta
    assert (m.title, m.author, m.publisher) == (
        "Lalka",
        "Bolesław Prus",
        "Państwowy Instytut Wydawniczy",
    )
    assert (m.isbn, m.published_year, m.language) == ("9788306024326", 1975, "pl")
    assert (m.series, m.series_index) == ("Biblioteka Klasyki Polskiej i Obcej", 12.0)
    assert m.description == "Powieść o Stanisławie Wokulskim."
    assert c.cover_url is None and c.note == "Warszawa"


def test_google_and_open_library_parse() -> None:
    from app.services.metadata.providers import google_books, open_library

    (g,) = google_books.parse(GOOGLE_DOLL)
    assert (g.meta.title, g.meta.isbn, g.meta.language, g.meta.published_year) == (
        "The Doll",
        "9781590174593",
        "en",
        2011,
    )
    assert g.meta.description == "A great novel."
    assert g.cover_url == "https://books.google.com/books/content?id=g1&zoom=1"
    (o,) = open_library.parse(OPEN_LIBRARY, Query(title="Lalka", language="pl"))
    assert o.meta.language == "pl" and o.meta.isbn == "9788306024326"
    assert o.cover_url == "https://covers.openlibrary.org/b/id/912117-L.jpg"
    assert o.meta.publisher is None  # several publishers: not this edition's


def test_lubimyczytac_parses_json_ld() -> None:
    assert lc.parse_search(LC_SEARCH) == [
        "https://lubimyczytac.pl/ksiazka/4801/lalka",
        "https://lubimyczytac.pl/ksiazka/99/lalka-tom-2",
    ]
    c = lc.parse_book(LC_BOOK, "https://lubimyczytac.pl/ksiazka/4801/lalka")
    assert c is not None
    assert (c.provider_id, c.meta.title, c.meta.author, c.meta.publisher) == (
        "4801",
        "Lalka",
        "Bolesław Prus",
        "Greg",
    )
    assert (c.meta.series, c.meta.series_index, c.meta.language) == (
        "Lektury z opracowaniem",
        7.0,
        "pl",
    )
    assert c.cover_url and c.cover_url.endswith("lalka-352x500.jpg")


def test_ranking_prefers_isbn_and_language() -> None:
    from app.services.metadata.providers import bn, google_books

    query = Query(title="Lalka", author="Bolesław Prus", isbn="9788306024326", language="pl")
    ranked = rank_candidates(query, bn.parse(BN_LALKA) + google_books.parse(GOOGLE_DOLL))
    assert [c.provider for c in ranked] == ["bn", "google_books"]
    assert ranked[0].score >= 0.97 and ranked[1].note == "Other language"
    assert confident(ranked) is ranked[0]
    loose = rank_candidates(Query(title="Lalka"), google_books.parse(GOOGLE_DOLL))
    assert confident(loose) is None


# --- HTTP: cache, rate limit, failures -------------------------------------------------------


def _recorder(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[httpx.MockTransport, list[str]]:
    seen: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)

    return httpx.MockTransport(wrapped), seen


def test_responses_are_cached(app: FastAPI, client: TestClient) -> None:
    transport, seen = _recorder(lambda r: httpx.Response(200, json=BN_LALKA))
    http = use_transport(app, transport)
    provider = PROVIDERS["bn"]
    first = provider.search(http, Query(isbn="9788306024326"), 3)
    second = provider.search(http, Query(isbn="9788306024326"), 3)
    assert first and [c.meta.title for c in second] == ["Lalka"]
    assert len(seen) == 1
    assert "isbnIssn=9788306024326" in seen[0]
    assert "Alexandria" in http._client.headers["User-Agent"]


def test_not_found_is_cached_but_errors_are_not(app: FastAPI, client: TestClient) -> None:
    statuses = iter([404, 503, 503, 200])
    transport, seen = _recorder(lambda r: httpx.Response(next(statuses), json={"items": []}))
    http = use_transport(app, transport)
    assert http.get("x", "https://example.org/a").status_code == 404
    assert http.get("x", "https://example.org/a").cached
    with pytest.raises(ProviderUnavailable):
        http.get("x", "https://example.org/b")
    with pytest.raises(ProviderUnavailable):
        http.get("x", "https://example.org/b")
    assert http.get("x", "https://example.org/b").status_code == 200
    assert len(seen) == 4


def test_timeouts_degrade(app: FastAPI, client: TestClient) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    http = use_transport(app, httpx.MockTransport(boom))
    with pytest.raises(ProviderUnavailable, match="timed out"):
        PROVIDERS["google_books"].search(http, Query(title="Lalka"), 3)


def test_rate_limit_spaces_requests_per_provider(app: FastAPI, client: TestClient) -> None:
    now = [100.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(round(seconds, 2))
        now[0] += seconds

    transport, _ = _recorder(lambda r: httpx.Response(200, text="{}"))
    http = PoliteClient(
        app.state.db, transport=transport, sleep=sleep, clock=lambda: now[0], check_host=None
    )
    http.get("lc", "https://example.org/1", interval=3.0)
    now[0] += 1.0
    http.get("lc", "https://example.org/2", interval=3.0)
    http.get("other", "https://example.org/3", interval=3.0)  # another provider: no wait
    http.get("lc", "https://example.org/2", interval=3.0)  # cached: no wait
    assert waits == [2.0]


def test_cache_expires(app: FastAPI, client: TestClient) -> None:
    transport, seen = _recorder(lambda r: httpx.Response(200, text=json.dumps({"ok": 1})))
    http = use_transport(app, transport)
    http.get("x", "https://example.org/c", ttl=timedelta(seconds=-1))
    http.get("x", "https://example.org/c")
    assert len(seen) == 2


def test_image_download_guards(app: FastAPI, client: TestClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "/page"})
        if request.url.path == "/page":
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>")
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"x" * 10)

    http = use_transport(app, httpx.MockTransport(handler))
    assert http.get_image("https://img.example.org/a.jpg") == b"x" * 10
    with pytest.raises(FetchError, match="not an image"):
        http.get_image("https://img.example.org/redirect")
    with pytest.raises(FetchError, match="larger"):
        http.get_image("https://img.example.org/a.jpg", max_bytes=5)
    with pytest.raises(FetchError, match="http"):
        http.get_image("file:///etc/passwd")


def test_private_hosts_are_refused() -> None:
    from app.services.metadata.http import check_public_host

    for url in ("http://127.0.0.1/a.jpg", "http://localhost/a.jpg", "http://10.0.0.5/x.png"):
        with pytest.raises(FetchError):
            check_public_host(url)
