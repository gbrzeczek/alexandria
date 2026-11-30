"""Discover: search open catalogues of public-domain books and add them to a library (SPEC §3.10).

Request handlers only read the local index or enqueue jobs (``catalog_sync``, ``fetch``), which run
in the fetch lane (``app.state.fetch_worker``) so downloads never wait behind a conversion.
"""

import json
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DiscoverEntry, DiscoverSource
from app.schemas import BookSource, DiscoverSourceCreate, DiscoverSourceOut, DiscoverSourcePatch
from app.services.discover import catalog
from app.services.discover.base import config
from app.services.discover.sources import SOURCES
from app.services.discover.sources.gutenberg import mirror_url, normalize_mirror
from app.services.discover.sources.opds import new_source_name, normalize_url
from app.services.errors import Conflict, Invalid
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
        url=str(config(source).get("url") or "") or None if source.kind == "opds" else None,
        syncing=catalog.active_sync(session, source.name) is not None,
        partial=source.partial,
        removable=source.kind == "opds",
    )


def list_sources(session: Session) -> list[DiscoverSourceOut]:
    # The built-in sources first (Wolne Lektury, Gutenberg), then OPDS catalogues by name.
    order = {"wolnelektury": 0, "gutenberg": 1}
    rows = sorted(
        session.scalars(select(DiscoverSource)),
        key=lambda s: (order.get(s.kind, 2), s.label.casefold()),
    )
    return [source_out(session, s) for s in rows]


def add_source(session: Session, worker: Worker, req: DiscoverSourceCreate) -> DiscoverSourceOut:
    """Add an OPDS catalogue and queue its first sync (which finds out if it is one)."""
    try:
        url = normalize_url(req.url)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    existing = list(session.scalars(select(DiscoverSource)))
    for s in existing:
        if s.kind == "opds" and config(s).get("url") == url:
            raise Conflict(f"This catalogue is already listed as {s.label}")
    label = (req.label or "").strip() or urlsplit(url).hostname or url
    source = DiscoverSource(
        name=new_source_name(url, {s.name for s in existing}),
        label=label[:200],
        kind="opds",
        enabled=True,
        config_json=json.dumps({"url": url}),
        entry_count=0,
        partial=False,
    )
    session.add(source)
    session.flush()
    catalog.enqueue_sync(session, worker, source)
    session.commit()
    return source_out(session, source)


def remove_source(session: Session, name: str) -> None:
    source = catalog.get_source(session, name)
    if source.kind != "opds":
        raise Invalid("Built-in sources can be turned off, not removed")
    if catalog.active_sync(session, name) is not None:
        raise Conflict("Wait until this catalogue has finished refreshing")
    catalog.drop_entries(session, name)
    session.delete(source)
    session.commit()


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
    url = impl.page_url(source_id) if impl is not None else None
    if url is None:
        url = session.scalar(
            select(DiscoverEntry.detail_url).where(
                DiscoverEntry.source == name, DiscoverEntry.source_id == source_id
            )
        )
    return BookSource(ref=ref, label=source.label if source is not None else name, url=url)
