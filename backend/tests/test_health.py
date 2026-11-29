"""Healthcheck endpoint: GET /api/v1/health."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import API


def test_health_ok(client: TestClient) -> None:
    r = client.get(f"{API}/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["checks"] == {"database": "ok", "storage": "ok", "worker": "ok"}


def test_health_degraded_when_worker_dead(app: FastAPI, client: TestClient) -> None:
    # Simulate a configured worker whose thread is missing/stopped.
    app.state.worker.concurrency = 1
    r = client.get(f"{API}/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["checks"]["worker"] == "error"
    assert body["checks"]["database"] == "ok"
    app.state.worker.concurrency = 0
