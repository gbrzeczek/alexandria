"""Periodic cleanup of soft-deleted books past the recovery window (default 14 days)."""

import logging
import threading
from datetime import timedelta

from app.core.db import Database
from app.services import books as book_service
from app.services.storage import Storage

logger = logging.getLogger(__name__)


def run_cleanup(db: Database, storage: Storage, retention: timedelta) -> int:
    """Permanently purge all trashed books older than ``retention``."""
    with db.sessionmaker() as session:
        purged = book_service.purge_expired_trash(session, storage, retention)
    if purged:
        logger.info("Purged %d expired book(s) from trash", len(purged))
    return len(purged)


class TrashScheduler:
    """Runs trash cleanup at start-up and hourly; follows the same pattern as Discover's."""

    def __init__(self, db: Database, storage: Storage, retention: timedelta) -> None:
        self.db = db
        self.storage = storage
        self.retention = retention
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, every_seconds: float = 3600.0) -> None:
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    run_cleanup(self.db, self.storage, self.retention)
                except Exception:
                    logger.exception("trash cleanup failed")
                self._stop.wait(every_seconds)

        self._thread = threading.Thread(target=loop, name="alexandria-trash-cleanup", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
