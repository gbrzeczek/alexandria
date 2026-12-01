"""Web clip addresses: validation and the normalised form used to spot repeat clips."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_URL_LENGTH = 2048

# Query parameters that only track where a click came from; they never change the page.
_TRACKING = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "yclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "ref_url",
    "_hsenc",
    "_hsmi",
    "mkt_tok",
    "spm",
}


def _tracking(name: str) -> bool:
    name = name.lower()
    return name in _TRACKING or name.startswith(("utm_", "pk_", "vero_"))


def check_url(url: str) -> str:
    """The URL stripped of surrounding space, or ``ValueError`` with an operator-facing reason."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Paste a link to a web page")
    if len(url) > MAX_URL_LENGTH:
        raise ValueError("That link is too long")
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 (raises on a malformed port)
    except ValueError as exc:
        raise ValueError("That is not a valid link") from exc
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http:// and https:// links can be clipped")
    if parts.username or parts.password:
        raise ValueError("Links with a login in them can't be clipped")
    return url


def normalize_url(url: str) -> str:
    """Lowercase scheme and host, no default port, fragment or tracking parameters.

    Two links to the same article normalise to the same string; this is what ``books.source_ref``
    stores (``web:<normalised URL>``).
    """
    parts = urlsplit(check_url(url))
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    port = parts.port
    netloc = (
        host
        if port is None or (scheme, port) in (("http", 80), ("https", 443))
        else f"{host}:{port}"
    )
    query = urlencode(
        [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _tracking(k)]
    )
    return urlunsplit((scheme, netloc, parts.path or "/", query, ""))


def host_label(url: str) -> str:
    """``www.example.com`` → ``example.com`` (for "From …" and file names)."""
    host = (urlsplit(url).hostname or url).lower()
    return host[4:] if host.startswith("www.") else host
