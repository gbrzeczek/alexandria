"""Normalized cover art: one ``cover.webp`` per asset (SPEC §3.4).

Any input image (JPEG, PNG, GIF, WebP, a rendered PDF page) becomes an RGB WebP at most
``MAX_SIZE`` pixels, EXIF orientation applied and transparency flattened onto parchment. We also
keep its dominant colour, shown while the image loads, and a short content hash used as the cache
key in cover URLs (``?v=``), so a changed cover is fetched again and an unchanged one never is.

Sources rank like metadata fields: an automatic step never replaces a cover the operator chose.
"""

import hashlib
import io
import os
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from app.models import BookAsset
from app.services.storage import Storage

COVER_NAME = "cover.webp"
MAX_SIZE = (800, 1200)
MIN_SIDE = 64
MAX_PIXELS = 60_000_000
PARCHMENT = (243, 234, 218)

# A rendered first page < embedded art < a provider's cover < anything the operator picked.
SOURCE_RANK = {"generated": 1, "embedded": 2, "provider": 3, "applied": 8, "upload": 9, "url": 9}


class CoverError(Exception):
    """The image cannot be used (not an image, too small, too large); message is user-facing."""


@dataclass
class NormalizedCover:
    data: bytes
    color: str
    version: str
    width: int
    height: int


def _rank(source: str | None) -> int:
    return SOURCE_RANK.get((source or "").split(":", 1)[0], 0)


def dominant_color(img: Image.Image) -> str:
    """The most common colour of a small, quantized copy (better than a muddy mean)."""
    small = img.convert("RGB").resize((40, 60), Image.Resampling.BILINEAR)
    quant = small.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
    palette = quant.getpalette() or []
    counts = sorted(quant.getcolors() or [], reverse=True)
    if not counts or not palette:
        r, g, b = small.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))  # type: ignore[misc]
        return f"#{r:02x}{g:02x}{b:02x}"
    index = counts[0][1]
    r, g, b = palette[index * 3 : index * 3 + 3]
    return f"#{r:02x}{g:02x}{b:02x}"


def normalize(raw: bytes) -> NormalizedCover:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(raw))
            if img.width * img.height > MAX_PIXELS:
                raise CoverError("The image is too large")
            img.load()
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise CoverError("That file is not an image Alexandria can read") from exc
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise CoverError("The image is too large") from exc

    if getattr(img, "n_frames", 1) > 1:
        img.seek(0)
    img = ImageOps.exif_transpose(img) or img
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        ground = Image.new("RGB", rgba.size, PARCHMENT)
        ground.paste(rgba, mask=rgba.getchannel("A"))
        img = ground
    else:
        img = img.convert("RGB")
    if min(img.size) < MIN_SIDE:
        raise CoverError(f"The image is too small (at least {MIN_SIDE} px on each side)")
    img.thumbnail(MAX_SIZE, Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "WEBP", quality=84, method=4)
    data = out.getvalue()
    return NormalizedCover(
        data=data,
        color=dominant_color(img),
        version=hashlib.sha256(data).hexdigest()[:12],
        width=img.width,
        height=img.height,
    )


def can_replace(asset: BookAsset, source: str) -> bool:
    """Whether an automatic ``source`` may replace the asset's current cover."""
    return asset.cover_path is None or _rank(source) >= _rank(asset.cover_source)


def install(storage: Storage, asset: BookAsset, cover: NormalizedCover, source: str) -> None:
    """Write ``cover.webp`` atomically and record it on the asset (caller commits)."""
    target = storage.asset_dir(asset.original_sha256) / COVER_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{COVER_NAME}.{os.getpid()}.part")
    tmp.write_bytes(cover.data)
    tmp.chmod(0o644)
    os.replace(tmp, target)
    asset.cover_path = COVER_NAME
    asset.cover_color = cover.color
    asset.cover_version = cover.version
    asset.cover_source = source[:32]


def remove(storage: Storage, asset: BookAsset) -> None:
    (storage.asset_dir(asset.original_sha256) / COVER_NAME).unlink(missing_ok=True)
    asset.cover_path = asset.cover_color = asset.cover_version = asset.cover_source = None


def read(storage: Storage, asset: BookAsset) -> bytes | None:
    if not asset.cover_path:
        return None
    path = storage.asset_dir(asset.original_sha256) / COVER_NAME
    return path.read_bytes() if path.exists() else None


def as_jpeg(webp: bytes, quality: int = 88) -> bytes:
    """Kindle-friendly JPEG copy of a normalized cover, for embedding into the EPUB."""
    img = Image.open(io.BytesIO(webp)).convert("RGB")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True, progressive=False)
    return out.getvalue()
