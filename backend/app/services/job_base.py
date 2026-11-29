"""Types shared by the worker and job handlers (kept free of worker internals)."""

import threading
from pathlib import Path
from typing import Protocol


class JobError(Exception):
    """A job failed for a reason worth showing the operator as is (no traceback)."""


class JobCancelled(Exception):
    """The operator cancelled the job."""


class JobInterrupted(Exception):
    """The server is shutting down; the job goes back to the queue."""


class JobContext(Protocol):
    """What a running handler may use. ``check()`` raises JobCancelled / JobInterrupted."""

    job_id: int
    payload: dict[str, object]
    work_dir: Path
    stop_event: threading.Event

    def log(self, stage: str, message: str) -> None: ...

    def progress(self, fraction: float, message: str | None = None) -> None: ...

    def check(self) -> None: ...

    @property
    def stopping(self) -> bool:
        """True once the job was cancelled or the server is shutting down."""
        ...
