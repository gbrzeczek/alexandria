"""Helpers shared by the source parsers."""

import hashlib
from pathlib import Path

CATALOGUE_MAX_BYTES = 200 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def conditional_headers(etag: str | None) -> dict[str, str]:
    """Request headers for a stored validator (``etag:…`` or ``modified:…``)."""
    if not etag:
        return {}
    kind, _, value = etag.partition(":")
    if kind == "etag" and value:
        return {"If-None-Match": value}
    if kind == "modified" and value:
        return {"If-Modified-Since": value}
    return {}


def validator(headers: dict[str, str]) -> str | None:
    lowered = {k.lower(): v for k, v in headers.items()}
    if lowered.get("etag"):
        return f"etag:{lowered['etag']}"[:200]
    if lowered.get("last-modified"):
        return f"modified:{lowered['last-modified']}"[:200]
    return None
