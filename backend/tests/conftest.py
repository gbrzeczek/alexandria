from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.metadata.http import PoliteClient
from app.services.worker import Worker

API = "/api/v1"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # worker_concurrency=0: no background threads; tests run jobs with ``app.state.worker.drain()``.
    return Settings(
        data_dir=tmp_path / "data",
        static_dir=None,
        max_upload_bytes=1024 * 1024,
        worker_concurrency=0,
        fetch_concurrency=0,
        calibre_bin="ebook-convert-not-installed",
        # Upload does not queue enrich jobs in tests unless a test turns this on.
        enrich_on_upload=False,
    )


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"test tried to reach the network: {request.url}")


def use_transport(app: FastAPI, transport: httpx.BaseTransport) -> PoliteClient:
    """Point metadata HTTP at ``transport`` (an ``httpx.MockTransport``); no sleeping."""
    app.state.metadata_http.close()
    client = PoliteClient(app.state.db, transport=transport, sleep=lambda _s: None, check_host=None)
    app.state.metadata_http = client
    app.state.enrich_handler.http = client
    app.state.catalog_handler.http = client
    app.state.fetch_handler.http = client
    app.state.clip_handler.http = client
    return client


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    use_transport(app, httpx.MockTransport(_no_network))
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def worker(app: FastAPI, client: TestClient) -> Worker:
    return app.state.worker


class Api:
    def __init__(self, client: TestClient) -> None:
        self.c = client

    def library(self, name: str) -> dict[str, Any]:
        r = self.c.post(f"{API}/libraries", json={"name": name})
        assert r.status_code == 201, r.text
        return r.json()

    def folder(self, library_id: int, name: str, parent_id: int | None = None) -> dict[str, Any]:
        r = self.c.post(
            f"{API}/libraries/{library_id}/folders", json={"name": name, "parent_id": parent_id}
        )
        assert r.status_code == 201, r.text
        return r.json()

    def upload(
        self, library_id: int, *files: tuple[str, bytes], folder_id: int | None = None
    ) -> list[dict[str, Any]]:
        data = {"folder_id": str(folder_id)} if folder_id is not None else {}
        r = self.c.post(
            f"{API}/libraries/{library_id}/books/upload",
            files=[("files", (name, body, "application/octet-stream")) for name, body in files],
            data=data,
        )
        assert r.status_code == 200, r.text
        return r.json()["results"]

    def add_book(self, library_id: int, name: str, body: bytes | None = None, **meta: Any) -> int:
        (res,) = self.upload(library_id, (name, body or name.encode() * 3))
        assert res["status"] == "added", res
        book_id = res["book"]["id"]
        if meta:
            r = self.c.patch(f"{API}/books/{book_id}", json=meta)
            assert r.status_code == 200, r.text
        return book_id

    def books(self, library_id: int, **params: Any) -> list[dict[str, Any]]:
        r = self.c.get(f"{API}/libraries/{library_id}/books", params=params)
        assert r.status_code == 200, r.text
        return r.json()["items"]

    def bulk(self, library_id: int, **body: Any) -> Any:
        return self.c.post(f"{API}/libraries/{library_id}/books/bulk", json=body)


@pytest.fixture
def api(client: TestClient) -> Api:
    return Api(client)
