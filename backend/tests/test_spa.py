"""Serving the built SPA: cache headers that let an installed app (PWA) pick up new builds."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def _client(tmp_path: Path) -> TestClient:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "icons").mkdir()
    (static / "index.html").write_text("<!doctype html><title>Alexandria</title>")
    (static / "sw.js").write_text("// worker")
    (static / "manifest.webmanifest").write_text('{"name": "Alexandria"}')
    (static / "assets" / "index-abc123.js").write_text("console.log(1)")
    (static / "icons" / "icon-192.png").write_bytes(b"\x89PNG")
    settings = Settings(
        data_dir=tmp_path / "data",
        static_dir=static,
        worker_concurrency=0,
        fetch_concurrency=0,
        enrich_on_upload=False,
    )
    return TestClient(create_app(settings))


def test_shell_worker_and_manifest_are_revalidated(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        for path in ("/", "/books/12/read", "/index.html", "/sw.js", "/manifest.webmanifest"):
            r = client.get(path)
            assert r.status_code == 200, path
            assert r.headers["cache-control"] == "no-cache", path
        assert (
            client.get("/sw.js")
            .headers["content-type"]
            .startswith(("text/javascript", "application/javascript"))
        )
        assert (
            client.get("/manifest.webmanifest")
            .headers["content-type"]
            .startswith("application/manifest+json")
        )
        assert "cache-control" not in client.get("/icons/icon-192.png").headers


def test_hashed_assets_are_immutable(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        r = client.get("/assets/index-abc123.js")
        assert r.status_code == 200
        assert "immutable" in r.headers["cache-control"]
        assert client.get("/assets/missing.js").status_code == 404
