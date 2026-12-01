"""Covers for web clips: the article's lead image above its title, or the title alone.

Set in EB Garamond, oxblood on parchment (SPEC §3.9). The font ships as the same two WOFF2
subsets the app uses (Latin and Latin Extended, which holds the Polish letters), so each
character is drawn with the subset that has it.
"""

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.services import covers

FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
_LATIN = FONTS / "eb-garamond-latin-wght-normal.woff2"
_LATIN_EXT = FONTS / "eb-garamond-latin-ext-wght-normal.woff2"
_FALLBACK = Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf")

SIZE = (800, 1200)
PARCHMENT = (243, 234, 218)
OXBLOOD = (127, 42, 51)
INK_MUTED = (111, 101, 86)
LINE = (221, 207, 182)
MARGIN = 72


@lru_cache(maxsize=64)
def _font(which: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = {"latin": _LATIN, "ext": _LATIN_EXT, "fallback": _FALLBACK}[which]
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default(size)


def _subset(ch: str) -> str:
    cp = ord(ch)
    if (
        cp < 0x100
        or 0x2000 <= cp <= 0x206F
        or cp in (0x0131, 0x0152, 0x0153, 0x02C6, 0x02DA, 0x02DC, 0x20AC, 0x2122, 0x2212, 0x2215)
    ):
        return "latin"
    if (
        cp < 0x0300
        or 0x1E00 <= cp <= 0x1EFF
        or 0x2C60 <= cp <= 0x2C7F
        or 0xA720 <= cp <= 0xA7FF
        or 0x20A0 <= cp <= 0x20C0
    ):
        return "ext"
    return "fallback" if _FALLBACK.exists() else "latin"


def _runs(text: str) -> list[tuple[str, str]]:
    runs: list[tuple[str, str]] = []
    for ch in text:
        which = _subset(ch)
        if runs and runs[-1][0] == which:
            runs[-1] = (which, runs[-1][1] + ch)
        else:
            runs.append((which, ch))
    return runs


def _width(text: str, size: int) -> float:
    return sum(_font(w, size).getlength(t) for w, t in _runs(text))


def _draw(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, size: int, fill) -> None:
    x, y = xy
    for which, run in _runs(text):
        font = _font(which, size)
        draw.text((x, y), run, font=font, fill=fill, anchor="ls")
        x += font.getlength(run)


def _wrap(text: str, size: int, width: float) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if _width(trial, size) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _fit(text: str, width: float, height: float, sizes: range) -> tuple[int, list[str]]:
    for size in sizes:
        lines = _wrap(text, size, width)
        if len(lines) * size * 1.18 <= height and all(_width(ln, size) <= width for ln in lines):
            return size, lines
    size = sizes[-1]
    lines = _wrap(text, size, width)
    max_lines = max(1, int(height // (size * 1.18)))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(" .,;:") + "…"
    return size, lines


def _spaced(text: str) -> str:
    return " ".join(text.upper())


def render(title: str, site: str | None, image: bytes | None = None) -> covers.NormalizedCover:
    """A cover for the clip; ``image`` (the lead image) is used when it can be read."""
    canvas = Image.new("RGB", SIZE, PARCHMENT)
    draw = ImageDraw.Draw(canvas)
    width = SIZE[0] - 2 * MARGIN
    top = MARGIN

    picture = None
    if image:
        try:
            picture = ImageOps.exif_transpose(Image.open(io.BytesIO(image))) or None
            if picture is not None:
                picture = picture.convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            picture = None
    if picture is not None and min(picture.size) >= 200:
        box = (SIZE[0] - 2 * 48, 640)
        fitted = ImageOps.contain(picture, box, Image.Resampling.LANCZOS)
        canvas.paste(fitted, ((SIZE[0] - fitted.width) // 2, 48))
        top = 48 + fitted.height + 56
        sizes = range(64, 35, -2)
    else:
        sizes = range(96, 43, -2)
        draw.line((MARGIN, MARGIN + 40, SIZE[0] - MARGIN, MARGIN + 40), fill=OXBLOOD, width=2)
        top = MARGIN + 160

    bottom = SIZE[1] - MARGIN - 70
    size, lines = _fit(title.strip() or "Untitled", width, bottom - top, sizes)
    y = top + size
    if picture is not None:  # centre the title in the space under the image
        y += max(0.0, (bottom - top - len(lines) * size * 1.18) / 2)
    for line in lines:
        _draw(draw, ((SIZE[0] - _width(line, size)) / 2, y), line, size, OXBLOOD)
        y += size * 1.18

    if site:
        label = _spaced(site[:40])
        small = 22
        while _width(label, small) > width and small > 14:
            small -= 1
        base = SIZE[1] - MARGIN
        draw.line((SIZE[0] / 2 - 40, base - 48, SIZE[0] / 2 + 40, base - 48), fill=LINE, width=1)
        _draw(draw, ((SIZE[0] - _width(label, small)) / 2, base), label, small, INK_MUTED)

    out = io.BytesIO()
    canvas.save(out, "PNG")
    return covers.normalize(out.getvalue())
