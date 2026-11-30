import hashlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy import update

from app.core.config import Settings
from app.models import Job
from app.schemas import JobStatus
from app.services import jobs as job_service
from app.services.job_base import JobContext
from app.services.sanitizer import verify_epub
from app.services.worker import Worker
from tests.conftest import API, Api
from tests.epubs import PANGRAM, make_epub, xhtml


def epub_bytes(tmp_path: Path, body: str = PANGRAM, encoding: str = "utf-8") -> bytes:
    path = make_epub(
        tmp_path / f"src-{abs(hash((body, encoding)))}.epub",
        {"ch1.xhtml": xhtml(f"<h1>Rozdział</h1><p>{body}</p>").encode(encoding)},
    )
    return path.read_bytes()


def jobs(api: Api, **params: object) -> dict:
    r = api.c.get(f"{API}/jobs", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def book(api: Api, book_id: int) -> dict:
    return api.c.get(f"{API}/books/{book_id}").json()


def test_epub_upload_is_queued_then_sanitized_by_worker(
    api: Api, worker: Worker, settings: Settings, tmp_path: Path
) -> None:
    lib = api.library("Domowa")
    data = epub_bytes(tmp_path, encoding="cp1250")
    book_id = api.add_book(lib["id"], "Lalka.epub", data)

    # Nothing converts inside the request: the job just waits in the queue.
    page = jobs(api)
    assert page["active"] == 1
    (job,) = page["items"]
    assert job["status"] == "queued" and job["type"] == "convert"
    assert job["title"] == "Lalka" and job["book_ids"] == [book_id]
    assert book(api, book_id)["conversion_status"] == "queued"

    assert worker.drain() == 1
    detail = api.c.get(f"{API}/jobs/{job['id']}").json()
    assert detail["status"] == "succeeded" and detail["progress"] == 1.0
    assert "sanitized" in detail["log_text"] and "Queued" in detail["log_text"]

    b = book(api, book_id)
    assert b["conversion_status"] == "ready"
    assert b["asset"]["epub_ready"] and b["asset"]["epub_size_bytes"] > 0
    assert b["language"] == "pl"  # filled from the sanitizer's guess

    sha = hashlib.sha256(data).hexdigest()
    asset_dir = settings.files_dir / sha
    assert (asset_dir / "original.epub").read_bytes() == data  # original untouched
    assert verify_epub(asset_dir / "book.epub") == []
    r = api.c.get(f"{API}/books/{book_id}/files/epub")
    assert r.status_code == 200 and r.headers["content-type"] == "application/epub+zip"
    assert jobs(api)["active"] == 0


def test_copy_in_another_library_shares_conversion(
    api: Api, worker: Worker, tmp_path: Path
) -> None:
    a, b = api.library("A"), api.library("B")
    data = epub_bytes(tmp_path)
    first = api.add_book(a["id"], "x.epub", data)
    worker.drain()
    (res,) = api.upload(b["id"], ("x.epub", data))
    assert res["book"]["conversion_status"] == "ready"  # no second conversion
    assert jobs(api)["total"] == 1
    assert book(api, first)["conversion_status"] == "ready"


def test_broken_epub_fails_with_message_and_can_be_retried(api: Api, worker: Worker) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "broken.epub", b"definitely not a zip " * 10)
    worker.drain()
    (job,) = jobs(api)["items"]
    assert job["status"] == "failed"
    assert "not a valid ZIP" in job["error_message"]
    assert book(api, book_id)["conversion_status"] == "failed"

    r = api.c.post(f"{API}/jobs/{job['id']}/retry")
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert book(api, book_id)["conversion_status"] == "queued"
    assert "— Retry —" in r.json()["log_text"]
    worker.drain()
    assert jobs(api)["items"][0]["status"] == "failed"
    assert api.c.post(f"{API}/jobs/{job['id']}/cancel").status_code == 422  # already finished


def test_cancel_queued_job(api: Api, worker: Worker, tmp_path: Path) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "a.epub", epub_bytes(tmp_path))
    (job,) = jobs(api)["items"]
    r = api.c.post(f"{API}/jobs/{job['id']}/cancel")
    assert r.json()["status"] == "cancelled"
    assert book(api, book_id)["conversion_status"] == "pending"
    assert worker.drain() == 0
    assert api.c.post(f"{API}/jobs/{job['id']}/retry").json()["status"] == "queued"


def test_reconvert_endpoint_and_conflicts(api: Api, worker: Worker, tmp_path: Path) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "a.epub", epub_bytes(tmp_path))
    r = api.c.post(f"{API}/books/{book_id}/convert", json={"mode": "auto"})
    assert r.status_code == 409  # upload already queued one
    worker.drain()
    r = api.c.post(f"{API}/books/{book_id}/convert", json={})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert r.json()["payload"] == {"mode": "auto"}
    worker.drain()
    # Wrong method for the format
    for mode in ("calibre", "ai_structured", "ai_agentic"):
        assert api.c.post(f"{API}/books/{book_id}/convert", json={"mode": mode}).status_code == 422
    assert api.c.post(f"{API}/books/{book_id}/convert", json={"mode": "magic"}).status_code == 422


def test_bulk_convert_skips_active(api: Api, worker: Worker, tmp_path: Path) -> None:
    lib = api.library("Domowa")
    a = api.add_book(lib["id"], "a.epub", epub_bytes(tmp_path, "pierwsza"))
    worker.drain()
    b = api.add_book(lib["id"], "b.epub", epub_bytes(tmp_path, "druga"))
    r = api.bulk(lib["id"], book_ids=[a, b], action="convert")
    assert r.status_code == 200, r.text
    assert r.json()["affected"] == [a]
    assert [s["book_id"] for s in r.json()["skipped"]] == [b]


def test_jobs_list_order_and_filters(api: Api, worker: Worker, tmp_path: Path) -> None:
    lib = api.library("Domowa")
    first = api.add_book(lib["id"], "a.epub", epub_bytes(tmp_path, "jeden"))
    worker.drain()
    api.add_book(lib["id"], "b.epub", epub_bytes(tmp_path, "dwa"))
    api.add_book(lib["id"], "c.epub", epub_bytes(tmp_path, "trzy"))
    items = jobs(api)["items"]
    assert [j["status"] for j in items] == ["queued", "queued", "succeeded"]
    assert [j["title"] for j in items[:2]] == ["b", "c"]  # queue order
    assert len(jobs(api, status="succeeded")["items"]) == 1
    assert [j["book_id"] for j in jobs(api, book_id=first)["items"]] == [first]


def test_deleting_book_cancels_its_job(api: Api, worker: Worker, tmp_path: Path) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "a.epub", epub_bytes(tmp_path))
    assert api.c.delete(f"{API}/books/{book_id}").status_code == 204
    (job,) = jobs(api)["items"]
    assert job["status"] == "cancelled" and job["asset_id"] is not None
    assert worker.drain() == 0
    assert api.c.delete(f"{API}/books/{book_id}", params={"permanent": True}).status_code == 204
    (job,) = jobs(api)["items"]
    assert job["asset_id"] is None


# --- Worker mechanics with a fake handler ---------------------------------------------------


class FakeHandler:
    def __init__(self, behaviour):  # type: ignore[no-untyped-def]
        self.behaviour = behaviour
        self.finalized: list[str] = []

    def on_enqueue(self, session, job) -> None:  # type: ignore[no-untyped-def]
        pass

    def run(self, ctx: JobContext) -> None:
        self.behaviour(ctx)

    def finalize(self, session, job, status) -> None:  # type: ignore[no-untyped-def]
        self.finalized.append(str(status))


def _enqueue(app: FastAPI, worker: Worker, job_type: str = "test") -> int:
    with app.state.db.sessionmaker() as s:
        job = job_service.enqueue(s, worker, job_type, payload={"n": 1})
        s.commit()
        return job.id


def _job(app: FastAPI, job_id: int) -> Job:
    with app.state.db.sessionmaker() as s:
        job = s.get(Job, job_id)
        assert job is not None
        return job


def test_progress_and_log_are_recorded(app: FastAPI, worker: Worker) -> None:
    def work(ctx: JobContext) -> None:
        assert ctx.payload == {"n": 1}
        ctx.log("step", "half way")
        ctx.progress(0.5, "Halfway there")
        assert ctx.work_dir.is_dir()

    handler = FakeHandler(work)
    worker.register("test", handler)
    job_id = _enqueue(app, worker)
    worker.drain()
    job = _job(app, job_id)
    assert job.status == "succeeded" and job.progress == 1.0 and job.attempts == 1
    assert "half way" in job.log_text
    assert handler.finalized == ["succeeded"]


def test_crash_is_recorded_as_failure(app: FastAPI, worker: Worker) -> None:
    def boom(ctx: JobContext) -> None:
        raise RuntimeError("kaboom")

    worker.register("test", FakeHandler(boom))
    job_id = _enqueue(app, worker)
    worker.drain()
    job = _job(app, job_id)
    assert job.status == "failed" and "kaboom" in (job.error_message or "")
    assert "Traceback" in job.log_text


def test_cancel_running_job(app: FastAPI, worker: Worker, api: Api) -> None:
    def long(ctx: JobContext) -> None:
        assert api.c.post(f"{API}/jobs/{ctx.job_id}/cancel").json()["cancel_requested"]
        for _ in range(1000):
            ctx.check()
        raise AssertionError("not cancelled")

    handler = FakeHandler(long)
    worker.register("test", handler)
    job_id = _enqueue(app, worker)
    worker.drain()
    assert _job(app, job_id).status == "cancelled"
    assert handler.finalized == ["cancelled"]


def test_shutdown_interrupts_and_requeues(app: FastAPI, worker: Worker) -> None:
    def interrupted(ctx: JobContext) -> None:
        ctx.stop_event.set()  # what Worker.stop() does
        ctx.check()

    worker.register("test", FakeHandler(interrupted))
    job_id = _enqueue(app, worker)
    worker.run_next()
    job = _job(app, job_id)
    assert job.status == "queued" and job.attempts == 0
    assert "will resume" in job.log_text


@pytest.mark.parametrize(("attempts", "expected"), [(1, "queued"), (3, "failed")])
def test_restart_recovers_stale_running_jobs(
    app: FastAPI, worker: Worker, attempts: int, expected: str
) -> None:
    handler = FakeHandler(lambda ctx: None)
    worker.register("test", handler)
    job_id = _enqueue(app, worker)
    with app.state.db.sessionmaker() as s:
        s.execute(update(Job).where(Job.id == job_id).values(status="running", attempts=attempts))
        s.commit()
    worker.recover()
    job = _job(app, job_id)
    assert job.status == expected
    if expected == "queued":
        assert "Interrupted by a restart" in job.log_text
        worker.drain()
        assert _job(app, job_id).status == JobStatus.succeeded
    else:
        assert handler.finalized == ["failed"]


def test_recovery_marks_book_failed_after_max_attempts(
    app: FastAPI, api: Api, worker: Worker, tmp_path: Path
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "a.epub", epub_bytes(tmp_path))
    with app.state.db.sessionmaker() as s:
        s.execute(update(Job).values(status="running", attempts=3))
        s.commit()
    worker.recover()
    assert book(api, book_id)["conversion_status"] == "failed"


def test_claim_is_exclusive(app: FastAPI, worker: Worker) -> None:
    worker.register("test", FakeHandler(lambda ctx: None))
    job_id = _enqueue(app, worker)
    other = Worker(app.state.db, worker.tmp_dir)
    other.register("test", FakeHandler(lambda ctx: None))
    assert worker._claim() == job_id
    assert other._claim() is None


def test_payload_round_trips(app: FastAPI, worker: Worker) -> None:
    job_id = _enqueue(app, worker, "unknown-type")
    assert json.loads(_job(app, job_id).payload_json) == {"n": 1}
    assert worker.drain() == 0  # no handler registered: never claimed
