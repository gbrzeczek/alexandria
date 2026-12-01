"""HTTP for metadata providers: cached in SQLite, rate-limited per provider, with timeouts.

AGENTS.md invariant 8. Successful responses (and 404s) are kept in ``metadata_cache`` so a repeat
lookup never reaches the provider. Errors (timeouts, 5xx, 429) are not cached and surface as
:class:`ProviderUnavailable`, which the enrich job logs and skips, so one provider being down only
means fewer candidates. Tests pass an ``httpx.MockTransport``; nothing reaches the network.
"""

import hashlib
import ipaddress
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete, select

from app.core.db import Database
from app.models import MetadataCache, utcnow

USER_AGENT = "Alexandria/0.1 (self-hosted ebook manager; +https://github.com/gbrzeczek/alexandria)"
DEFAULT_TTL = timedelta(days=30)
NOT_FOUND_TTL = timedelta(days=2)


class ProviderUnavailable(Exception):
    """The provider timed out, refused, or answered with an error; try again later."""


class FetchError(Exception):
    """An image (cover) URL could not be fetched; the message is shown to the operator."""


@dataclass
class Response:
    status_code: int
    text: str
    cached: bool = False

    def json(self) -> object:
        import json

        return json.loads(self.text)


@dataclass
class Download:
    status_code: int
    url: str  # after redirects
    size: int
    headers: dict[str, str]


def _key(provider: str, url: str) -> str:
    return hashlib.sha256(f"{provider} {url}".encode()).hexdigest()


def check_public_host(url: str) -> None:
    """Refuse URLs that resolve to loopback, private or link-local addresses (SSRF guard)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("Only http:// and https:// image links work")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise FetchError(f"Cannot resolve {parts.hostname}") from exc
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if not addr.is_global:
            raise FetchError("That address is on a private network")


class PoliteClient:
    def __init__(
        self,
        db: Database,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 8.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        check_host: Callable[[str], None] | None = check_public_host,
    ) -> None:
        self.db = db
        self.sleep = sleep
        self.clock = clock
        self.check_host = check_host
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 4.0)),
            headers={"User-Agent": USER_AGENT, "Accept-Language": "pl,en;q=0.8"},
            follow_redirects=True,
        )
        self._locks: dict[str, threading.Lock] = {}
        self._last: dict[str, float] = {}
        self._guard = threading.Lock()
        self.requests: list[str] = []  # URLs actually sent (tests, logs)

    def close(self) -> None:
        self._client.close()

    def _wait_turn(self, provider: str, interval: float) -> threading.Lock:
        with self._guard:
            lock = self._locks.setdefault(provider, threading.Lock())
        lock.acquire()
        last = self._last.get(provider)
        if last is not None:
            wait = last + interval - self.clock()
            if wait > 0:
                self.sleep(wait)
        return lock

    def get(
        self,
        provider: str,
        url: str,
        params: dict[str, str | int] | None = None,
        *,
        interval: float = 1.0,
        ttl: timedelta = DEFAULT_TTL,
    ) -> Response:
        full = str(httpx.URL(url, params=params or {}))
        key = _key(provider, full)
        now = utcnow()
        with self.db.sessionmaker() as s:
            row = s.get(MetadataCache, key)
            if row is not None and row.expires_at > now:
                return Response(row.status_code, row.body, cached=True)

        lock = self._wait_turn(provider, interval)
        try:
            self.requests.append(full)
            try:
                r = self._client.get(full)
            except httpx.TimeoutException as exc:
                raise ProviderUnavailable("timed out") from exc
            except httpx.HTTPError as exc:
                raise ProviderUnavailable(f"unreachable ({type(exc).__name__})") from exc
            finally:
                self._last[provider] = self.clock()
        finally:
            lock.release()

        if r.status_code == 429:
            raise ProviderUnavailable("rate limited (HTTP 429)")
        if r.status_code >= 500 or r.status_code in (401, 403):
            raise ProviderUnavailable(f"HTTP {r.status_code}")
        if r.status_code not in (200, 404):
            raise ProviderUnavailable(f"HTTP {r.status_code}")
        body = r.text
        with self.db.sessionmaker() as s:
            s.merge(
                MetadataCache(
                    key=key,
                    provider=provider,
                    url=full,
                    status_code=r.status_code,
                    body=body,
                    fetched_at=now,
                    expires_at=now + (ttl if r.status_code == 200 else NOT_FOUND_TTL),
                )
            )
            s.commit()
        return Response(r.status_code, body)

    def get_image(
        self,
        url: str,
        *,
        max_bytes: int = 15 * 1024 * 1024,
        headers: dict[str, str] | None = None,
        provider: str | None = None,
        interval: float = 0.0,
    ) -> bytes:
        """Download an image (not cached). Raises :class:`FetchError` with a readable reason.

        Redirects are followed by hand (at most 4) so every hop passes the host check. With a
        ``provider``, requests are spaced by ``interval`` seconds like :meth:`get`.
        """
        if provider is None:
            return self._get_image(url, max_bytes, headers)
        lock = self._wait_turn(provider, interval)
        try:
            return self._get_image(url, max_bytes, headers)
        finally:
            self._last[provider] = self.clock()
            lock.release()

    def _get_image(self, url: str, max_bytes: int, headers: dict[str, str] | None) -> bytes:
        try:
            for _ in range(5):
                if self.check_host is not None:
                    self.check_host(url)
                elif not url.startswith(("http://", "https://")):
                    raise FetchError("Only http:// and https:// image links work")
                self.requests.append(url)
                with self._client.stream(
                    "GET",
                    url,
                    headers={"Accept": "image/*", **(headers or {})},
                    follow_redirects=False,
                ) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = str(r.url.join(r.headers["location"]))
                        continue
                    if r.status_code != 200:
                        raise FetchError(f"The server answered HTTP {r.status_code}")
                    kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    if (
                        kind
                        and not kind.startswith("image/")
                        and kind != "application/octet-stream"
                    ):
                        raise FetchError("That link is not an image")
                    chunks, size = [], 0
                    for chunk in r.iter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise FetchError(
                                f"The image is larger than {max_bytes // (1024 * 1024)} MB"
                            )
                        chunks.append(chunk)
                    return b"".join(chunks)
            raise FetchError("Too many redirects")
        except httpx.TimeoutException as exc:
            raise FetchError("The image server timed out") from exc
        except httpx.HTTPError as exc:
            raise FetchError("Could not download the image") from exc

    def download(
        self,
        provider: str,
        url: str,
        dest: Path,
        *,
        max_bytes: int,
        interval: float = 1.0,
        headers: dict[str, str] | None = None,
        check: Callable[[], None] | None = None,
        timeout: float = 60.0,
    ) -> Download:
        """Stream ``url`` into ``dest`` (not cached), spaced like :meth:`get`.

        Redirects are followed by hand so every hop passes the host check. ``304`` (for a
        conditional request) and ``404`` come back as a status; timeouts, 429, 401/403 and 5xx
        raise :class:`ProviderUnavailable`; anything else unusable raises :class:`FetchError`.
        ``check`` runs between chunks (job cancellation). ``timeout`` (seconds between bytes) is
        longer than for lookups: catalogue pages and books come from slower servers.
        """
        lock = self._wait_turn(provider, interval)
        try:
            for _ in range(5):
                if self.check_host is not None:
                    self.check_host(url)
                elif not url.startswith(("http://", "https://")):
                    raise FetchError("Only http:// and https:// links work")
                self.requests.append(url)
                try:
                    with self._client.stream(
                        "GET",
                        url,
                        headers=headers or {},
                        follow_redirects=False,
                        timeout=httpx.Timeout(timeout, connect=10.0),
                    ) as r:
                        if r.is_redirect and r.headers.get("location"):
                            url = str(r.url.join(r.headers["location"]))
                            continue
                        if r.status_code in (304, 404, 410):
                            return Download(r.status_code, url, 0, dict(r.headers))
                        if r.status_code == 429:
                            raise ProviderUnavailable("rate limited (HTTP 429)")
                        if r.status_code >= 500 or r.status_code in (401, 403):
                            raise ProviderUnavailable(f"HTTP {r.status_code}")
                        if r.status_code != 200:
                            raise FetchError(f"The server answered HTTP {r.status_code}")
                        size = 0
                        with dest.open("wb") as out:
                            for chunk in r.iter_bytes():
                                size += len(chunk)
                                if size > max_bytes:
                                    raise FetchError(
                                        f"The file is larger than {max_bytes // (1024 * 1024)} MB"
                                    )
                                out.write(chunk)
                                if check is not None:
                                    check()
                        return Download(200, url, size, dict(r.headers))
                except httpx.TimeoutException as exc:
                    raise ProviderUnavailable("timed out") from exc
                except httpx.HTTPError as exc:
                    raise ProviderUnavailable(f"unreachable ({type(exc).__name__})") from exc
            raise FetchError("Too many redirects")
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        finally:
            self._last[provider] = self.clock()
            lock.release()


def purge_expired(db: Database) -> int:
    with db.sessionmaker() as s:
        res = s.execute(delete(MetadataCache).where(MetadataCache.expires_at <= utcnow()))
        s.commit()
        return int(res.rowcount or 0)  # type: ignore[attr-defined]


def cached_count(db: Database, provider: str) -> int:
    with db.sessionmaker() as s:
        return len(
            s.scalars(select(MetadataCache.key).where(MetadataCache.provider == provider)).all()
        )
