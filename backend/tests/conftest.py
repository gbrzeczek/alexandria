from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

API = "/api/v1"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", static_dir=None, max_upload_bytes=1024 * 1024)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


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
