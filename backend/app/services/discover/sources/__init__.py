"""Discover sources by kind (SPEC §3.10)."""

from app.services.discover.base import Source
from app.services.discover.sources.gutenberg import Gutenberg
from app.services.discover.sources.opds import Opds
from app.services.discover.sources.wolnelektury import WolneLektury

SOURCES: dict[str, Source] = {s.kind: s for s in (WolneLektury(), Gutenberg(), Opds())}

__all__ = ["SOURCES"]
