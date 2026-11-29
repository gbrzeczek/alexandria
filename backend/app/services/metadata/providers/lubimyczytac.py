"""Lubimyczytać: Polish covers, descriptions and series. **Disabled by default.**

There is no public API. Its robots.txt allows search and book pages for generic crawlers, but the
terms of service (``/informacje-prawne``, §2 ust. 6) forbid automated downloading of the site's
content and bots querying its servers. So this provider is off unless the operator turns it on in
Settings, accepting that responsibility. When on, it is as gentle as we can make it: one search and
at most two book pages per lookup, three seconds apart, cached for 30 days.

Book pages are read from their schema.org ``Book`` JSON-LD and Open Graph tags, which change far
less often than the visual markup.
"""

import json
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.services.metadata.fields import Metadata, isbn13, join_authors
from app.services.metadata.http import PoliteClient
from app.services.metadata.providers.base import Candidate, Query

BASE = "https://lubimyczytac.pl"
SEARCH = f"{BASE}/szukaj/ksiazki"
_BOOK_HREF = re.compile(r"^(?:https://lubimyczytac\.pl)?/ksiazka/(\d+)/[\w-]+")


def parse_search(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    urls: list[str] = []
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if _BOOK_HREF.match(href) and "/opinia/" not in href:
            url = urljoin(BASE, href.split("?")[0])
            if url not in urls:
                urls.append(url)
    return urls


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []


def parse_book(html: str, url: str) -> Candidate | None:
    soup = BeautifulSoup(html, "html.parser")
    data: dict[str, Any] = {}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            parsed = json.loads(script.string or "")
        except ValueError:
            continue
        for obj in _as_list(
            parsed.get("@graph") if isinstance(parsed, dict) and "@graph" in parsed else parsed
        ):
            if isinstance(obj, dict) and obj.get("@type") == "Book":
                data = obj
                break
        if data:
            break

    def og(prop: str) -> str | None:
        tag = soup.find("meta", property=prop)
        return str(tag["content"]).strip() if tag and tag.get("content") else None

    title = data.get("name") or og("og:title")
    if not title:
        return None
    authors = [a.get("name") if isinstance(a, dict) else a for a in _as_list(data.get("author"))]
    series = index = None
    for link in soup.find_all("a", href=re.compile(r"/cykl/")):
        text = link.get_text(" ", strip=True)
        if m := re.match(r"^(?:Cykl:\s*)?(.+?)\s*\(tom\s*(\d+(?:[.,]\d+)?)\)", text):
            series, index = m.group(1), float(m.group(2).replace(",", "."))
        elif text:
            series = text.removeprefix("Cykl:").strip()
        break
    publisher = data.get("publisher")
    if isinstance(publisher, dict):
        publisher = publisher.get("name")
    m = _BOOK_HREF.match(url)
    return Candidate(
        provider="lubimyczytac",
        provider_label="Lubimyczytać",
        provider_id=m.group(1) if m else url,
        meta=Metadata(
            title=title,
            author=join_authors(authors),
            isbn=isbn13(str(data.get("isbn") or "")),
            publisher=publisher,
            published_year=data.get("datePublished"),
            language=data.get("inLanguage") or "pl",
            description=data.get("description") or og("og:description"),
            series=series,
            series_index=index,
        ),
        cover_url=(data.get("image") if isinstance(data.get("image"), str) else None)
        or og("og:image"),
        url=url,
    ).normalized()


class Lubimyczytac:
    name = "lubimyczytac"
    label = "Lubimyczytać"
    interval = 3.0

    def search(self, http: PoliteClient, query: Query, limit: int) -> list[Candidate]:
        phrase = query.isbn or query.text()
        if not phrase:
            return []
        r = http.get(self.name, SEARCH, {"phrase": phrase}, interval=self.interval)
        if r.status_code != 200:
            return []
        out = []
        for url in parse_search(r.text)[: min(limit, 2)]:
            page = http.get(self.name, url, interval=self.interval)
            if page.status_code == 200 and (c := parse_book(page.text, url)):
                out.append(c)
        return out
