import pytest

from tests.conftest import API, Api


@pytest.fixture
def lib(api: Api) -> int:
    lib_id = api.library("Domowa")["id"]
    api.add_book(lib_id, "1.epub", title="Lalka", author="Bolesław Prus", published_year=1890)
    api.add_book(
        lib_id, "2.epub", title="Zażółć gęślą jaźń", author="Żeromski", notes="wydanie solidne"
    )
    api.add_book(
        lib_id,
        "solaris_pl.mobi",
        title="Solaris",
        author="Stanisław Lem",
        series="Dzieła zebrane",
        isbn="9788308049256",
        published_year=1961,
    )
    api.add_book(lib_id, "4.epub", title="Ziemia obiecana", author="Władysław Reymont")
    return lib_id


def titles(api: Api, lib: int, **params: object) -> list[str]:
    return [b["title"] for b in api.books(lib, **params)]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("lalka", ["Lalka"]),
        ("zazolc gesla", ["Zażółć gęślą jaźń"]),  # ASCII query finds Polish text
        ("ZAŻÓŁĆ JAŹŃ", ["Zażółć gęślą jaźń"]),
        ("bolesław", ["Lalka"]),
        ("boleslaw prus", ["Lalka"]),
        ("wladyslaw", ["Ziemia obiecana"]),
        ("stani", ["Solaris"]),  # prefix match
        ("dzieła", ["Solaris"]),  # series
        ("9788308049256", ["Solaris"]),  # isbn
        ("solaris_pl", ["Solaris"]),  # original filename
        ("solidne", ["Zażółć gęślą jaźń"]),  # notes
        ("lem lalka", []),  # every token must match
    ],
)
def test_fts_search(api: Api, lib: int, query: str, expected: list[str]) -> None:
    assert sorted(titles(api, lib, q=query)) == sorted(expected)


def test_search_ignores_fts_syntax(api: Api, lib: int) -> None:
    assert titles(api, lib, q='"lalka" OR NEAR(') == []
    assert titles(api, lib, q='lalka"') == ["Lalka"]
    assert len(titles(api, lib, q="   ")) == 4


def test_search_index_follows_edits_and_deletes(api: Api, lib: int) -> None:
    (book,) = api.books(lib, q="lalka")
    api.c.patch(f"{API}/books/{book['id']}", json={"title": "Faraon"})
    assert titles(api, lib, q="lalka") == []
    assert titles(api, lib, q="faraon") == ["Faraon"]
    api.c.delete(f"{API}/books/{book['id']}")
    assert titles(api, lib, q="faraon") == []


def test_search_is_scoped_to_library(api: Api, lib: int) -> None:
    other = api.library("Praca")["id"]
    assert titles(api, other, q="lalka") == []


def test_sort_by_title_uses_polish_collation(api: Api, lib: int) -> None:
    assert titles(api, lib, sort="title", order="asc") == [
        "Lalka",
        "Solaris",
        "Zażółć gęślą jaźń",
        "Ziemia obiecana",
    ]


def test_sort_by_author_and_year(api: Api, lib: int) -> None:
    by_author = [b["author"] for b in api.books(lib, sort="author", order="asc")]
    assert by_author == ["Bolesław Prus", "Stanisław Lem", "Władysław Reymont", "Żeromski"]
    years = [b["published_year"] for b in api.books(lib, sort="published_year", order="desc")]
    assert years == [1961, 1890, None, None]  # missing values last
    years = [b["published_year"] for b in api.books(lib, sort="published_year", order="asc")]
    assert years[:2] == [1890, 1961]


def test_sort_by_date_added_default_newest_first(api: Api, lib: int) -> None:
    assert titles(api, lib)[0] == "Ziemia obiecana"
    assert titles(api, lib, order="asc")[0] == "Lalka"


def test_sort_by_last_sent_and_filters(api: Api, lib: int) -> None:
    assert len(titles(api, lib, sort="last_sent")) == 4
    assert titles(api, lib, format="mobi") == ["Solaris"]
    assert len(titles(api, lib, sent=False)) == 4


def test_favorites_filter(api: Api, lib: int) -> None:
    (book,) = api.books(lib, q="solaris")
    api.c.patch(f"{API}/books/{book['id']}", json={"is_favorite": True})
    assert titles(api, lib, favorite=True) == ["Solaris"]
    assert len(titles(api, lib, favorite=False)) == 3


def test_pagination(api: Api, lib: int) -> None:
    r = api.c.get(f"{API}/libraries/{lib}/books", params={"limit": 3, "page": 2}).json()
    assert r["total"] == 4 and len(r["items"]) == 1
