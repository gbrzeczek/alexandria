"""FastAPI application: JSON API under /api/v1 plus the built Vue SPA."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from app.api.router import api_router
from app.core import telemetry
from app.core.config import Settings, get_settings
from app.core.crypto import SecretBox, load_or_create_key
from app.core.db import Database
from app.core.migrate import upgrade_to_head
from app.services import auth as auth_service
from app.services import clips, discover, enrichment, sending
from app.services.conversion import JOB_TYPE, ConvertHandler
from app.services.converter.llm import default_factory
from app.services.discover.catalog import CATALOG_SYNC, CatalogSyncHandler, Scheduler
from app.services.discover.fetch import FETCH, FetchHandler
from app.services.errors import ServiceError
from app.services.metadata.http import PoliteClient
from app.services.storage import Storage
from app.services.trash import TrashScheduler
from app.services.worker import Lanes, Worker


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        upgrade_to_head(settings.sqlalchemy_url)
        app.state.storage.ensure_dirs()
        app.state.worker.start()  # recovers jobs a previous process left running
        app.state.fetch_worker.start()
        if settings.worker_concurrency > 0:
            app.state.trash_scheduler.start()
        if settings.fetch_concurrency > 0:
            app.state.discover_scheduler.start()
        try:
            yield
        finally:
            app.state.discover_scheduler.stop()
            app.state.trash_scheduler.stop()
            app.state.fetch_worker.stop()
            app.state.worker.stop()
            app.state.metadata_http.close()
            app.state.db.engine.dispose()

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="Alexandria", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db = Database(settings.sqlalchemy_url)
    app.state.storage = storage = Storage(settings.files_dir, settings.tmp_dir)
    app.state.secret_box = box = SecretBox(
        load_or_create_key(settings.secret_key, settings.data_dir / ".secret_key")
    )
    app.state.login_limiter = auth_service.LoginRateLimiter(
        max_attempts=settings.auth_rate_limit_max,
        window_seconds=settings.auth_rate_limit_window_seconds,
    )
    app.state.worker = worker = Worker(
        db,
        settings.tmp_dir,
        concurrency=settings.worker_concurrency,
        poll_seconds=settings.worker_poll_seconds,
        max_attempts=settings.job_max_attempts,
    )
    app.state.convert_handler = ConvertHandler(
        db, storage, settings, box, default_factory(settings.ai_request_timeout_seconds)
    )
    worker.register(JOB_TYPE, app.state.convert_handler)
    app.state.metadata_http = PoliteClient(db, timeout=settings.metadata_timeout_seconds)
    app.state.enrich_handler = enrich = enrichment.EnrichHandler(
        db,
        storage,
        settings,
        box,
        default_factory(settings.ai_request_timeout_seconds),
        app.state.metadata_http,
    )
    for job_type in enrichment.JOB_TYPES:
        worker.register(job_type, enrich)
    app.state.send_handler = sending.SendHandler(db, storage, settings, box)
    worker.register(sending.SEND, app.state.send_handler)
    # Conversions embed the book's current metadata and cover into the new EPUB.
    app.state.convert_handler.embed_metadata = enrich.embed_into

    # Discover's lane: downloads and catalogue syncs never wait behind a conversion.
    app.state.fetch_worker = fetch_worker = Worker(
        db,
        settings.tmp_dir,
        concurrency=settings.fetch_concurrency,
        poll_seconds=settings.worker_poll_seconds,
        max_attempts=settings.job_max_attempts,
        name="fetch",
    )
    app.state.catalog_handler = CatalogSyncHandler(db, settings, app.state.metadata_http)
    fetch_worker.register(CATALOG_SYNC, app.state.catalog_handler)
    app.state.fetch_handler = FetchHandler(db, storage, settings, app.state.metadata_http, worker)
    fetch_worker.register(FETCH, app.state.fetch_handler)
    app.state.clip_handler = clips.ClipHandler(
        db,
        storage,
        settings,
        app.state.metadata_http,
        worker,
        box,
        default_factory(settings.ai_request_timeout_seconds),
    )
    fetch_worker.register(clips.CLIP, app.state.clip_handler)
    assert set(discover.JOB_TYPES) | set(clips.JOB_TYPES) == set(fetch_worker.handlers)
    app.state.lanes = Lanes(worker, fetch_worker)
    app.state.discover_scheduler = Scheduler(
        db, fetch_worker, timedelta(days=settings.discover_sync_interval_days)
    )
    app.state.trash_scheduler = TrashScheduler(
        db, storage, timedelta(days=settings.trash_retention_days)
    )

    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    app.include_router(api_router)

    if settings.static_dir and settings.static_dir.is_dir():
        _mount_spa(app, settings.static_dir)
    return app


# The app shell, the service worker and the web app manifest must be revalidated on every load,
# or an installed app (PWA) keeps starting an old build; hashed bundle files never change.
_REVALIDATE = {"Cache-Control": "no-cache"}
_IMMUTABLE = "public, max-age=31536000, immutable"
_REVALIDATED_FILES = {"index.html", "sw.js", "manifest.webmanifest"}


class _ImmutableFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = _IMMUTABLE
        return response


def _mount_spa(app: FastAPI, static_dir: Path) -> None:
    index = static_dir / "index.html"
    if (static_dir / "assets").is_dir():
        app.mount("/assets", _ImmutableFiles(directory=static_dir / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str) -> FileResponse:
        candidate = (static_dir / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(static_dir.resolve()):
            headers = _REVALIDATE if candidate.name in _REVALIDATED_FILES else None
            return FileResponse(candidate, headers=headers)
        return FileResponse(index, headers=_REVALIDATE)


app = create_app()
telemetry.start(app)
