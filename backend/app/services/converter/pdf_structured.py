"""Mode A — structured PDF → EPUB through the BYOK models (SPEC §3.3).

1. Classify every page with pymupdf: text layer present, or scanned (little text, images).
2. Text pages are chunked and sent to the Text model, which strips running headers/footers, repairs
   broken lines and Polish/English hyphenation and marks chapter headings in Markdown.
3. Scanned pages are rendered and sent in batches to the Vision model for transcription.
4. The Markdown is split into chapters and packed with ebooklib; the caller sanitizes it.
"""

from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

from app.services.job_base import JobContext, JobError
from app.services.sanitizer import guess_language

from .epub_builder import build_epub, markdown_to_chapters, strip_fences
from .llm import ChatClient, Message, TokenBudget, image_part

MIN_TEXT_CHARS = 60
RENDER_DPI = 150
MAX_RENDER_PX = 1800

TEXT_SYSTEM = """You turn raw text extracted from a PDF book into clean Markdown for an ebook.
Rules:
- Remove running headers, running footers, page numbers and print artefacts.
- Join broken lines into paragraphs and separate paragraphs with one blank line.
- Rejoin words hyphenated across line breaks (Polish and English), but keep real hyphens \
("biało-czerwony", "well-known").
- Mark chapter titles as "# Title" and section titles as "## Title".{toc}
- Keep every sentence of the body text in its original language. Never translate, summarise, \
shorten or comment.
- Preserve diacritics exactly (ą ć ę ł ń ó ś ź ż and others); keep the source's quotes and dashes.
- Use *italics* only where the source clearly emphasises text.
- Reply with the Markdown only, no preamble and no code fences."""

VISION_SYSTEM = """You transcribe scanned book pages into clean Markdown for an ebook.
Rules:
- Transcribe the body text of every page in order, in its original language. Never translate, \
summarise or skip text.
- Leave out running headers, running footers and page numbers.
- Join lines into paragraphs; rejoin words hyphenated at line ends.
- Mark chapter titles as "# Title" and section titles as "## Title".{toc}
- Preserve diacritics exactly (ą ć ę ł ń ó ś ź ż and others).
- Reply with the Markdown only, no preamble and no code fences."""


@dataclass
class PdfPage:
    number: int  # 1-based
    text: str
    scanned: bool


@dataclass
class PdfInspection:
    pages: list[PdfPage]
    toc: list[str] = field(default_factory=list)
    title: str | None = None
    author: str | None = None

    @property
    def scanned_count(self) -> int:
        return sum(p.scanned for p in self.pages)

    @property
    def kind(self) -> str:
        if not self.pages:
            return "empty"
        if self.scanned_count == 0:
            return "text-based"
        if self.scanned_count == len(self.pages):
            return "scanned"
        return "mixed"


def open_pdf(path: Path) -> fitz.Document:
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise JobError("The PDF cannot be opened (damaged or not a PDF)") from exc
    if doc.needs_pass:
        doc.close()
        raise JobError("The PDF is password-protected")
    return doc


def inspect_pdf(path: Path) -> PdfInspection:
    with open_pdf(path) as doc:
        pages = []
        for page in doc:
            text = page.get_text("text") or ""
            has_images = bool(page.get_images(full=False))
            scanned = len(text.strip()) < MIN_TEXT_CHARS and has_images
            pages.append(PdfPage(page.number + 1, text, scanned))
        toc = [t[1].strip() for t in doc.get_toc(simple=True) if t[0] <= 2 and t[1].strip()]
        meta = doc.metadata or {}
        return PdfInspection(
            pages=pages,
            toc=toc[:200],
            title=(meta.get("title") or "").strip() or None,
            author=(meta.get("author") or "").strip() or None,
        )


def render_page(doc: fitz.Document, number: int, dpi: int = RENDER_DPI) -> bytes:
    page = doc[number - 1]
    zoom = dpi / 72
    longest = max(page.rect.width, page.rect.height) * zoom
    if longest > MAX_RENDER_PX:
        zoom *= MAX_RENDER_PX / longest
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
    return pix.tobytes("jpeg", jpg_quality=78)


def _toc_hint(toc: list[str]) -> str:
    if not toc:
        return ""
    listed = "; ".join(toc[:60])
    return f"\n- The table of contents lists these headings (use them when you meet them): {listed}"


@dataclass
class _Request:
    kind: str  # "text" | "vision"
    pages: list[PdfPage]


def plan_requests(
    pages: list[PdfPage], *, chunk_chars: int, batch_pages: int, text_available: bool
) -> list[_Request]:
    """Group consecutive pages into model requests, keeping page order."""
    requests: list[_Request] = []
    for page in pages:
        kind = "vision" if page.scanned or not text_available else "text"
        if kind == "text" and not page.text.strip():
            continue  # blank page
        last = requests[-1] if requests else None
        if last and last.kind == kind:
            if (
                kind == "text"
                and sum(len(p.text) for p in last.pages) + len(page.text) <= chunk_chars
            ):
                last.pages.append(page)
                continue
            if kind == "vision" and len(last.pages) < batch_pages:
                last.pages.append(page)
                continue
        requests.append(_Request(kind, [page]))
    return requests


def _page_range(pages: list[PdfPage]) -> str:
    a, b = pages[0].number, pages[-1].number
    return f"page {a}" if a == b else f"pages {a}–{b}"


def convert(
    ctx: JobContext,
    src: Path,
    *,
    text_llm: ChatClient | None,
    vision_llm: ChatClient | None,
    budget: TokenBudget,
    title: str,
    author: str | None,
    language: str | None,
    identifier: str,
    chunk_chars: int,
    batch_pages: int,
) -> Path:
    if text_llm is None and vision_llm is None:
        raise JobError(
            "PDF conversion needs an AI model. Add a text model (and a vision model for scanned "
            "PDFs) in Settings, then reconvert."
        )
    info = inspect_pdf(src)
    if not info.pages:
        raise JobError("The PDF has no pages")
    toc_note = f", TOC found ({len(info.toc)} entries)" if info.toc else ""
    ctx.log("inspect", f"{info.kind} PDF, {len(info.pages)} pages{toc_note}")
    if info.scanned_count and vision_llm is None:
        raise JobError(
            f"{info.scanned_count} of {len(info.pages)} pages are scanned images; add a vision "
            "model in Settings to read them"
        )
    if text_llm is None:
        ctx.log("inspect", "no text model configured; the vision model reads every page")

    requests = plan_requests(
        info.pages,
        chunk_chars=chunk_chars,
        batch_pages=batch_pages,
        text_available=text_llm is not None,
    )
    if not requests:
        raise JobError("The PDF has no extractable text")
    n_text = sum(r.kind == "text" for r in requests)
    n_vision = len(requests) - n_text
    ctx.log("extract", f"{len(info.pages)} pages → {n_text} text chunks, {n_vision} image batches")
    ctx.progress(0.05, "Inspected the PDF")

    toc = _toc_hint(info.toc)
    parts: list[str] = []
    with open_pdf(src) as doc:
        for i, req in enumerate(requests, 1):
            ctx.check()
            where = _page_range(req.pages)
            tail = parts[-1][-400:] if parts else ""
            continuity = (
                f"\n\n(The previous part ended with: “…{tail}”. Continue from there without "
                "repeating it; do not add a heading unless the source starts a new chapter.)"
                if tail
                else ""
            )
            messages: list[Message]
            if req.kind == "text":
                assert text_llm is not None
                raw = "\n\n".join(f"[page {p.number}]\n{p.text}" for p in req.pages)
                messages = [
                    {"role": "system", "content": TEXT_SYSTEM.format(toc=toc)},
                    {"role": "user", "content": f"Text of {where}:{continuity}\n\n{raw}"},
                ]
                result = text_llm.complete(messages)
                budget.add(result, estimate_from=raw)
                stage = "clean"
            else:
                assert vision_llm is not None
                content: list[Message] = [
                    {"type": "text", "text": f"Scanned {where}, in order.{continuity}"}
                ]
                content += [image_part(render_page(doc, p.number), "image/jpeg") for p in req.pages]
                messages = [
                    {"role": "system", "content": VISION_SYSTEM.format(toc=toc)},
                    {"role": "user", "content": content},
                ]
                result = vision_llm.complete(messages)
                budget.add(result, estimate_from="x" * 4000 * len(req.pages))
                stage = "transcribe"
            md = strip_fences(result.text)
            if not md.strip():
                ctx.log(stage, f"{where}: the model returned nothing")
            parts.append(md)
            ctx.log(stage, f"{where} ok ({i} of {len(requests)})")
            ctx.progress(0.05 + 0.85 * i / len(requests), f"{stage.capitalize()} {where}")
        cover = (render_page(doc, 1, dpi=110), "jpg")

    markdown = "\n\n".join(parts)
    if len(markdown.strip()) < 20:
        raise JobError("The models returned no usable text for this PDF")
    book_title = title or info.title or src.stem
    chapters = markdown_to_chapters(markdown, fallback_title=book_title)
    ctx.log("pack", f"{len(chapters)} chapters, {budget.used:,} tokens used")
    out = ctx.work_dir / "ai.epub"
    build_epub(
        out,
        title=book_title,
        author=author or info.author,
        language=language or guess_language(markdown),
        identifier=identifier,
        chapters=chapters,
        cover=cover,
    )
    return out
