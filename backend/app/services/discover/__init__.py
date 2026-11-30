"""Discover: search open catalogues of public-domain books and add them to a library (SPEC §3.10).

Request handlers only read the local index or enqueue jobs (``catalog_sync``, ``fetch``), which run
in the fetch lane (``app.state.fetch_worker``) so downloads never wait behind a conversion.
"""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DiscoverSource
from app.schemas import BookSource, DiscoverSourceOut, DiscoverSourcePatch
from app.services.discover import catalog
from app.services.discover.sources import SOURCES
from app.services.discover.sources.gutenberg import mirror_url, normalize_mirror
from app.services.errors import Invalid
from app.services.worker import Worker

JOB_TYPES = (catalog.CATALOG_SYNC, "fetch")


def source_out(session: Session, source: DiscoverSource) -> DiscoverSourceOut:
    return DiscoverSourceOut(
        name=source.name,
        label=source.label,
        kind=source.kind,
        enabled=source.enabled,
        synced_at=source.synced_at,
        entry_count=source.entry_count,
        last_error=source.last_error,
        mirror_url=mirror_url(source) if source.kind == "gutenberg" else None,
        syncing=catalog.active_sync(session, source.name) is not None,
    )


def list_sources(session: Session) -> list[DiscoverSourceOut]:
    rows = session.scalars(select(DiscoverSource).order_by(DiscoverSource.name.desc()))
    return [source_out(session, s) for s in rows]


def update_source(
    session: Session, worker: Worker, name: str, patch: DiscoverSourcePatch
) -> DiscoverSourceOut:
    source = catalog.get_source(session, name)
    fields = patch.model_dump(exclude_unset=True)
    if "mirror_url" in fields:
        if source.kind != "gutenberg":
            raise Invalid("Only Project Gutenberg has a mirror setting")
        try:
            mirror = normalize_mirror(fields["mirror_url"])
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
        config = json.loads(source.config_json or "{}")
        if mirror:
            config["mirror_url"] = mirror
        else:
            config.pop("mirror_url", None)
        source.config_json = json.dumps(config)
    if fields.get("enabled") is not None:
        turned_on = fields["enabled"] and not source.enabled
        source.enabled = fields["enabled"]
        if turned_on and source.synced_at is None and catalog.active_sync(session, name) is None:
            catalog.enqueue_sync(session, worker, source)
    session.commit()
    return source_out(session, source)


def sync_now(session: Session, worker: Worker, name: str) -> DiscoverSourceOut:
    source = catalog.get_source(session, name)
    catalog.enqueue_sync(session, worker, source)
    session.commit()
    return source_out(session, source)


def book_source(session: Session, ref: str | None) -> BookSource | None:
    """The source a fetched book came from (``gutenberg:1342``), for the book page."""
    if not ref or ":" not in ref:
        return None
    name, source_id = ref.split(":", 1)
    source = session.get(DiscoverSource, name)
    impl = SOURCES.get(source.kind) if source is not None else None
    return BookSource(
        ref=ref,
        label=source.label if source is not None else name,
        url=impl.page_url(source_id) if impl is not None else None,
    )
