"""Bounded, SQLite-backed background worker (SPEC §3.3, AGENTS.md invariant 4).

Jobs are rows in ``jobs``; request handlers only enqueue them. ``Worker`` runs up to
``concurrency`` jobs at a time on daemon threads. Claiming is a conditional UPDATE, so a job runs at
most once even if several processes share the database. On startup, jobs left ``running`` by a crash
are requeued (or failed after ``max_attempts``). On shutdown, running jobs are interrupted and go
back to the queue.
"""

import json
import logging
import shutil
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.core import telemetry
from app.core.db import Database
from app.models import Job, utcnow
from app.schemas import JobStatus
from app.services.job_base import JobCancelled, JobContext, JobError, JobInterrupted

logger = logging.getLogger("alexandria.worker")

LOG_LIMIT_CHARS = 256 * 1024
PROGRESS_WRITE_INTERVAL = 0.4
CANCEL_POLL_INTERVAL = 0.5


class Handler(Protocol):
    def on_enqueue(self, session: Session, job: Job) -> None:
        """Called in the enqueueing transaction (new job or retry)."""
        ...

    def run(self, ctx: JobContext) -> None: ...

    def finalize(self, session: Session, job: Job, status: JobStatus) -> None:
        """Called in a fresh session after the job leaves ``running`` (any outcome)."""
        ...


def append_log(session: Session, job_id: int, stage: str, message: str) -> None:
    stamp = datetime.now().astimezone().strftime("%H:%M:%S")
    lines = "".join(f"{stamp}  {stage:<9} {line}\n" for line in (message.splitlines() or [""]))
    session.execute(
        text("UPDATE jobs SET log_text = substr(log_text || :line, -:limit) WHERE id = :id"),
        {"line": lines, "limit": LOG_LIMIT_CHARS, "id": job_id},
    )


@dataclass
class RunningJob:
    job_id: int
    payload: dict[str, object]
    work_dir: Path
    db: Database
    stop_event: threading.Event
    cancel_event: threading.Event = field(default_factory=threading.Event)
    _last_progress: float = 0.0
    _last_cancel_poll: float = 0.0

    def log(self, stage: str, message: str) -> None:
        logger.info("job %s %s: %s", self.job_id, stage, message)
        with self.db.sessionmaker() as s:
            append_log(s, self.job_id, stage, message)
            s.commit()

    def progress(self, fraction: float, message: str | None = None) -> None:
        now = time.monotonic()
        if message is None and now - self._last_progress < PROGRESS_WRITE_INTERVAL:
            return
        self._last_progress = now
        values: dict[str, object] = {"progress": max(0.0, min(1.0, fraction))}
        if message is not None:
            values["progress_message"] = message[:500]
        with self.db.sessionmaker() as s:
            s.execute(update(Job).where(Job.id == self.job_id).values(**values))
            s.commit()

    def check(self) -> None:
        if self.stop_event.is_set():
            raise JobInterrupted
        now = time.monotonic()
        if not self.cancel_event.is_set() and now - self._last_cancel_poll >= CANCEL_POLL_INTERVAL:
            self._last_cancel_poll = now
            with self.db.sessionmaker() as s:
                if s.scalar(select(Job.cancel_requested).where(Job.id == self.job_id)):
                    self.cancel_event.set()
        if self.cancel_event.is_set():
            raise JobCancelled

    @property
    def stopping(self) -> bool:
        """True when the job should stop as soon as possible (cancel or shutdown)."""
        return self.stop_event.is_set() or self.cancel_event.is_set()


class Worker:
    def __init__(
        self,
        db: Database,
        tmp_dir: Path,
        *,
        concurrency: int = 1,
        poll_seconds: float = 1.0,
        max_attempts: int = 3,
        name: str = "worker",
    ) -> None:
        self.db = db
        # Several workers can share the queue as lanes: each claims, recovers and runs only the
        # job types registered on it (e.g. downloads never wait behind a long conversion).
        self.name = name
        self.tmp_dir = tmp_dir
        self.concurrency = max(0, concurrency)
        self.poll_seconds = poll_seconds
        self.max_attempts = max_attempts
        self.handlers: dict[str, Handler] = {}
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._wake = threading.Condition()
        self._claim_lock = threading.Lock()
        self._running: dict[int, RunningJob] = {}
        self._running_lock = threading.Lock()

    # --- lifecycle --------------------------------------------------------------------------

    def register(self, job_type: str, handler: Handler) -> None:
        self.handlers[job_type] = handler

    def start(self) -> None:
        self.recover()
        self._stop.clear()
        for i in range(self.concurrency):
            t = threading.Thread(target=self._loop, name=f"alexandria-{self.name}-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self.wake()
        for t in self._threads:
            t.join(timeout)
        self._threads.clear()

    def wake(self) -> None:
        with self._wake:
            self._wake.notify_all()

    def is_healthy(self) -> bool:
        """True when background worker threads are alive (or disabled with concurrency=0)."""
        if self.concurrency == 0:
            return True
        return (
            not self._stop.is_set()
            and len(self._threads) == self.concurrency
            and all(t.is_alive() for t in self._threads)
        )

    def request_cancel(self, job_id: int) -> None:
        with self._running_lock:
            running = self._running.get(job_id)
        if running:
            running.cancel_event.set()

    # --- recovery ---------------------------------------------------------------------------

    def recover(self) -> None:
        """Requeue this lane's jobs a previous process left ``running`` (or fail them)."""
        with self.db.sessionmaker() as s:
            stale = list(
                s.scalars(
                    select(Job).where(
                        Job.status == JobStatus.running, Job.type.in_(list(self.handlers))
                    )
                )
            )
            for job in stale:
                if job.cancel_requested:
                    self._finish(s, job, JobStatus.cancelled, None)
                    append_log(s, job.id, "worker", "Cancelled (the server restarted meanwhile)")
                elif job.attempts >= self.max_attempts:
                    msg = f"Stopped by server restarts {job.attempts} times; giving up"
                    self._finish(s, job, JobStatus.failed, msg)
                    append_log(s, job.id, "worker", msg)
                else:
                    job.status = JobStatus.queued
                    job.progress = 0.0
                    job.progress_message = None
                    append_log(s, job.id, "worker", "Interrupted by a restart; queued again")
            s.commit()
            for job in stale:
                if job.status != JobStatus.queued:
                    self._call_finalize(s, job)

    # --- execution --------------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                ran = self.run_next()
            except Exception:  # never let the thread die
                logger.exception("worker loop error")
                ran = False
            if not ran:
                with self._wake:
                    self._wake.wait(self.poll_seconds)

    def drain(self, max_jobs: int = 100) -> int:
        """Run queued jobs synchronously until none are left (tests, CLI)."""
        count = 0
        while count < max_jobs and self.run_next():
            count += 1
        return count

    def _claim(self) -> int | None:
        with self._claim_lock, self.db.sessionmaker() as s:
            candidates = s.scalars(
                select(Job.id)
                .where(Job.status == JobStatus.queued, Job.type.in_(list(self.handlers)))
                .order_by(Job.created_at, Job.id)
                .limit(5)
            ).all()
            for job_id in candidates:
                res = s.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.status == JobStatus.queued)
                    .values(
                        status=JobStatus.running,
                        started_at=utcnow(),
                        finished_at=None,
                        progress=0.0,
                        progress_message=None,
                        error_message=None,
                        attempts=Job.attempts + 1,
                    )
                )
                if res.rowcount:  # type: ignore[attr-defined]
                    s.commit()
                    return job_id
            return None

    def run_next(self) -> bool:
        job_id = self._claim()
        if job_id is None:
            return False
        self._run(job_id)
        return True

    def _run(self, job_id: int) -> None:
        with self.db.sessionmaker() as s:
            job = s.get(Job, job_id)
            assert job is not None
            job_type = job.type
            handler = self.handlers[job_type]
            payload = json.loads(job.payload_json or "{}")
        work_dir = self.tmp_dir / f"job-{job_id}"
        running = RunningJob(job_id, payload, work_dir, self.db, self._stop)
        with self._running_lock:
            self._running[job_id] = running

        with telemetry.job(job_type, job_id) as span:
            status, error = self._run_handler(handler, running)
            if error:
                telemetry.job_failed(span, error)

        with self.db.sessionmaker() as s:
            job = s.get(Job, job_id)
            assert job is not None
            if status == JobStatus.queued:
                job.status = JobStatus.queued
                job.progress = 0.0
                job.progress_message = None
                job.started_at = None
                job.attempts = max(0, job.attempts - 1)
            else:
                self._finish(s, job, status, error)
            s.commit()
            self._call_finalize(s, job)

    def _run_handler(self, handler: Handler, running: RunningJob) -> tuple[JobStatus, str | None]:
        status, error = JobStatus.succeeded, None
        try:
            shutil.rmtree(running.work_dir, ignore_errors=True)
            running.work_dir.mkdir(parents=True, exist_ok=True)
            running.check()
            handler.run(running)
        except JobCancelled:
            status = JobStatus.cancelled
            running.log("worker", "Cancelled")
        except JobInterrupted:
            status = JobStatus.queued
            running.log("worker", "Interrupted by shutdown; will resume after restart")
        except JobError as exc:
            status, error = JobStatus.failed, str(exc)
            running.log("error", error)
        except Exception as exc:
            status, error = JobStatus.failed, f"Unexpected error: {type(exc).__name__}: {exc}"
            logger.exception("job %s crashed", running.job_id)
            running.log("error", "".join(traceback.format_exception(exc))[-4000:])
        finally:
            with self._running_lock:
                self._running.pop(running.job_id, None)
            shutil.rmtree(running.work_dir, ignore_errors=True)
        return status, error

    @staticmethod
    def _finish(s: Session, job: Job, status: JobStatus, error: str | None) -> None:
        job.status = status
        job.error_message = error
        job.finished_at = utcnow()
        if status == JobStatus.succeeded:
            job.progress = 1.0
            job.progress_message = "Done"

    def _call_finalize(self, s: Session, job: Job) -> None:
        handler = self.handlers.get(job.type)
        if handler is None:
            return
        try:
            handler.finalize(s, job, JobStatus(job.status))
            s.commit()
        except Exception:
            s.rollback()
            logger.exception("finalize failed for job %s", job.id)

    def finalize_now(self, s: Session, job: Job) -> None:
        """Run a handler's finalize for a job that ended outside the worker (e.g. cancelled)."""
        self._call_finalize(s, job)


class Lanes:
    """The app's workers; picks the one that runs a job type (for retry, cancel, wake)."""

    def __init__(self, *workers: Worker) -> None:
        self.workers = workers

    def for_type(self, job_type: str) -> Worker:
        for w in self.workers:
            if job_type in w.handlers:
                return w
        return self.workers[0]
