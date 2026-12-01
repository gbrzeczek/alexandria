"""The article's images: pick the real address, download politely, convert for e-readers.

Photos become JPEG and diagrams/screenshots (few colours or transparency) PNG, at most 1600 px on
the long side: Kindle does not reliably show WebP or AVIF, and phone-sized originals waste space.
"""

import base64
import binascii
import io
import re
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes, urljoin, urlsplit

import lxml.html
from PIL import Image, ImageOps, UnidentifiedImageError

from app.services.metadata.http import FetchError, PoliteClient

MAX_SIDE = 1600
MIN_SIDE = 48
MAX_PIXELS = 60_000_000
MAX_IMAGE_BYTES = 15 * 1024 * 1024

_LAZY_SRCSET = ("data-srcset", "data-lazy-srcset", "srcset")
_LAZY_SRC = (
    "data-src",
    "data-lazy-src",
    "data-original",
    "data-lazy",
    "data-url",
    "data-hi-res-src",
)
_UNREADABLE = {"image/jxl", "image/svg+xml", "image/heic", "image/heif"}
_SRCSET_ITEM = re.compile(r"\s*([^\s,][^\s]*?)(?:\s+(\d+(?:\.\d+)?)([wx]))?\s*(?:,|$)")


class ImageError(Exception):
    """An image could not be used; the message goes to the job log."""


@dataclass
class ImageFile:
    name: str  # e.g. ``img-003.jpg``
    media_type: str
    data: bytes
    width: int
    height: int


def _placeholder(value: str) -> bool:
    # Tiny inline GIF/SVG stand-ins that lazy loaders swap out.
    return value.startswith("data:") and len(value) < 400


def _from_srcset(value: str) -> str | None:
    best: tuple[float, str] | None = None
    for m in _SRCSET_ITEM.finditer(value):
        url = m.group(1)
        if not url:
            continue
        size = float(m.group(2) or 1)
        score = size * (1000 if m.group(3) == "x" else 1)
        if best is None or score > best[0]:
            best = (score, url)
    return best[1] if best else None


def best_url(img: lxml.html.HtmlElement, base: str) -> str | None:
    """The address of the actual image, resolved against ``base``."""
    candidates: list[str] = []
    for attr in _LAZY_SRCSET:
        url = _from_srcset((img.get(attr) or "").strip())
        if url and not _placeholder(url):
            candidates.append(url)
    # lxml does not know <source> is empty and nests the <img> inside it.
    picture = next((a for a in img.iterancestors() if a.tag == "picture"), None)
    if picture is not None:
        for source in picture.iter("source"):
            if (source.get("type") or "").lower() in _UNREADABLE or source.get("media"):
                continue  # a format Pillow can't read, or an art-directed crop for small screens
            v = (source.get("srcset") or source.get("data-srcset") or "").strip()
            if v and (url := _from_srcset(v)):
                candidates.append(url)
    for attr in (*_LAZY_SRC, "src"):
        if (v := (img.get(attr) or "").strip()) and not _placeholder(v):
            candidates.append(v)
    for url in candidates:
        if url.startswith("data:"):
            return url
        full = urljoin(base, url)
        if urlsplit(full).scheme in ("http", "https"):
            return full
    return None


def _decode_data_url(url: str) -> bytes:
    head, _, payload = url.partition(",")
    if not head.startswith("data:image/"):
        raise ImageError("Inline data that is not an image")
    try:
        if head.endswith(";base64"):
            return base64.b64decode(payload, validate=False)
        return unquote_to_bytes(payload)
    except (binascii.Error, ValueError) as exc:
        raise ImageError("Broken inline image") from exc


def convert(raw: bytes, stem: str) -> ImageFile | None:
    """``None`` for tracking pixels and icons; :class:`ImageError` for unreadable data."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(raw))
            if img.width * img.height > MAX_PIXELS:
                raise ImageError("The image is too large")
            img.load()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageError("Not an image Alexandria can read (SVG is not supported yet)") from exc
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageError("The image is too large") from exc
    if getattr(img, "n_frames", 1) > 1:
        img.seek(0)
    img = ImageOps.exif_transpose(img) or img
    if img.width < MIN_SIDE and img.height < MIN_SIDE:
        return None
    alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
    img = img.convert("RGBA" if alpha else "RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    few_colours = img.getcolors(maxcolors=256) is not None
    out = io.BytesIO()
    if alpha or few_colours:
        img.save(out, "PNG", optimize=True)
        return ImageFile(f"{stem}.png", "image/png", out.getvalue(), img.width, img.height)
    img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
    return ImageFile(f"{stem}.jpg", "image/jpeg", out.getvalue(), img.width, img.height)


@dataclass
class Limits:
    count: int = 60
    total_bytes: int = 40 * 1024 * 1024


def fetch_all(
    http: PoliteClient,
    urls: list[str],
    *,
    page_url: str,
    limits: Limits,
    log: Callable[[str], None],
    check: Callable[[], None],
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, ImageFile | str]:
    """Download and convert each distinct URL: an :class:`ImageFile`, or why it failed.

    Tiny images (tracking pixels, icons) map to ``""`` and are left out of the book silently.
    """
    out: dict[str, ImageFile | str] = {}
    total = 0
    unique = list(dict.fromkeys(urls))
    referer = {"Referer": page_url}
    for i, url in enumerate(unique):
        check()
        if progress:
            progress(i, len(unique))
        if len([v for v in out.values() if isinstance(v, ImageFile)]) >= limits.count:
            out[url] = f"more than {limits.count} images"
            continue
        try:
            if url.startswith("data:"):
                raw = _decode_data_url(url)
            else:
                host = urlsplit(url).hostname or ""
                raw = http.get_image(
                    url,
                    max_bytes=MAX_IMAGE_BYTES,
                    headers=referer,
                    provider=f"web-img:{host}",
                    interval=0.25,
                )
            total += len(raw)
            if total > limits.total_bytes:
                out[url] = f"the images add up to more than {limits.total_bytes // 2**20} MB"
                continue
            converted = convert(raw, f"img-{i + 1:03d}")
        except (FetchError, ImageError) as exc:
            out[url] = str(exc)
            log(f"Image skipped ({exc}): {_short(url)}")
            continue
        out[url] = converted if converted is not None else ""
    return out


def _short(url: str) -> str:
    return url if len(url) <= 120 else url[:117] + "…"
