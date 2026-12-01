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
_WS = re.compile(r"\s+")
_FAVICON_NAME = re.compile(r"(?:^|[._-])(?:favicons?|apple-touch-icon)(?:$|[._-])", re.I)
_FAVICON_SERVICE = re.compile(
    r"(?:google\.com/s2/favicons|gstatic\.com/faviconV2|"
    r"icons\.duckduckgo\.com/ip[23]/|faviconkit\.com/|icon\.horse/icon/)",
    re.I,
)
_ICON_CLASS = re.compile(
    r"(?:^|\s)(?:favicon|site-icon|link-icon|external-icon|external-link-icon|"
    r"wp-smiley|emoji|twemoji|inline-icon)(?:\s|$)",
    re.I,
)
_BLOCK_IN_LINK = frozenset(
    {"div", "p", "figure", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "blockquote"}
)
_HTML_PX = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*$", re.I)
_CSS_LEN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(px|em|rem|pt|ex)?\s*$", re.I)
_STYLE_DIM = re.compile(r"(?:^|;)\s*(width|height)\s*:\s*([^;!]+)", re.I)
_TW_RESPONSIVE_DIM = re.compile(r"(?:^|\s)[a-z0-9-]+:(?:w|h|size)-")
_TW_DIM = re.compile(
    r"(?:^|\s)(w|h|size)-(?:(\d+(?:\.\d+)?)|\[(\d+(?:\.\d+)?)(px|em|rem|pt|ex)\])(?=\s|$)"
)
_UNIT_PX = {"px": 1.0, "em": 16.0, "rem": 16.0, "pt": 4.0 / 3.0, "ex": 8.0}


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


def _is_favicon_url(url: str) -> bool:
    if url.startswith("data:"):
        return False
    parts = urlsplit(url)
    if _FAVICON_SERVICE.search(f"{parts.netloc}{parts.path}"):
        return True
    name = parts.path.rstrip("/").rsplit("/", 1)[-1]
    return bool(_FAVICON_NAME.search(name))


def _html_px(value: str | None) -> float | None:
    if not value:
        return None
    m = _HTML_PX.match(value)
    return float(m.group(1)) if m else None


def _css_px(value: str) -> float | None:
    m = _CSS_LEN.match(value)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if not unit:
        return 0.0 if num == 0 else None
    return num * _UNIT_PX[unit]


def _style_dims(style: str) -> tuple[float | None, float | None]:
    w = h = None
    for m in _STYLE_DIM.finditer(style):
        px = _css_px(m.group(2))
        if px is None:
            continue
        if m.group(1).lower() == "width":
            w = px
        else:
            h = px
    return w, h


def _tw_dims(classes: str) -> tuple[float | None, float | None]:
    if not classes or _TW_RESPONSIVE_DIM.search(classes):
        return None, None
    w = h = None
    for m in _TW_DIM.finditer(classes):
        prop, scale, arb, unit = m.groups()
        px = float(scale) * 4.0 if scale is not None else float(arb) * _UNIT_PX[unit.lower()]
        if prop in ("w", "size"):
            w = px
        if prop in ("h", "size"):
            h = px
    return w, h


def _el_dims(el: lxml.html.HtmlElement, *, html_attrs: bool) -> tuple[float | None, float | None]:
    w = _html_px(el.get("width")) if html_attrs else None
    h = _html_px(el.get("height")) if html_attrs else None
    tw, th = _tw_dims(el.get("class") or "")
    sw, sh = _style_dims(el.get("style") or "")
    return (
        sw if sw is not None else (tw if tw is not None else w),
        sh if sh is not None else (th if th is not None else h),
    )


def _is_small_dims(w: float | None, h: float | None) -> bool:
    if (w is not None and w <= 2) or (h is not None and h <= 2):
        return True
    return w is not None and h is not None and w < MIN_SIDE and h < MIN_SIDE


def _inline_wrapper(img: lxml.html.HtmlElement) -> lxml.html.HtmlElement | None:
    parent = img.getparent()
    if (
        parent is not None
        and isinstance(parent.tag, str)
        and parent.tag.lower() == "span"
        and not _WS.sub(" ", parent.text_content()).strip()
    ):
        return parent
    return None


def _in_figure(img: lxml.html.HtmlElement) -> bool:
    for anc in img.iterancestors():
        if not isinstance(anc.tag, str):
            continue
        tag = anc.tag.lower()
        if tag == "figcaption":
            return False
        if tag == "figure":
            return True
    return False


def _in_text_link(img: lxml.html.HtmlElement, w: float | None, h: float | None) -> bool:
    if (w is not None and w >= 100) or (h is not None and h >= 100) or _in_figure(img):
        return False
    for anc in img.iterancestors():
        if not isinstance(anc.tag, str):
            continue
        if anc.tag.lower() == "a":
            if not _WS.sub(" ", anc.text_content()).strip():
                return False
            return not any(
                isinstance(d.tag, str) and d.tag.lower() in _BLOCK_IN_LINK
                for d in anc.iterdescendants()
            )
    return False


def is_decorative(img: lxml.html.HtmlElement, url: str | None = None) -> bool:
    """True for tracking pixels, favicons, tiny icons and inline icons inside text links."""
    if url and _is_favicon_url(url):
        return True
    wrapper = _inline_wrapper(img)
    for el in (img, wrapper):
        if el is not None and _ICON_CLASS.search(el.get("class") or ""):
            return True
    w, h = _el_dims(img, html_attrs=True)
    if wrapper is not None:
        pw, ph = _el_dims(wrapper, html_attrs=False)
        w = w if w is not None else pw
        h = h if h is not None else ph
    if _is_small_dims(w, h):
        return True
    return _in_text_link(img, w, h)


def drop_decorative(root: lxml.html.HtmlElement, base: str) -> None:
    """Remove decorative inline/link icons and tracking pixels while keeping surrounding text."""
    for img in list(root.iter("img")):
        if img.getparent() is None:
            continue
        if is_decorative(img, best_url(img, base)):
            img.drop_tree()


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
