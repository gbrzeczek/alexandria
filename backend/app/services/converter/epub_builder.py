"""Turn the Markdown the models return into chapters and pack them with ebooklib."""

import re
from dataclasses import dataclass
from html import escape
from pathlib import Path

from ebooklib import epub

BOOK_CSS = """\
body { margin: 0 5%; line-height: 1.5; }
h1, h2, h3 { line-height: 1.2; page-break-after: avoid; }
h1 { margin: 2em 0 1em; text-align: center; }
p { margin: 0; text-indent: 1.4em; text-align: justify; }
h1 + p, h2 + p, h3 + p, hr + p, blockquote + p { text-indent: 0; }
hr.scene { border: 0; text-align: center; margin: 1.2em 0; }
hr.scene::after { content: "* * *"; }
blockquote { margin: 1em 1.5em; font-style: italic; }
"""

_FENCE = re.compile(r"^```[a-z]*\s*$|^```\s*$", re.M)
_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_LIST = re.compile(r"^(?:[-*•]|\d+[.)])\s+(.*)$")
_HR = re.compile(r"^\s*(?:\*\s*){3,}$|^\s*(?:-\s*){3,}$|^\s*(?:_\s*){3,}$")


@dataclass
class Chapter:
    title: str
    body: str  # XHTML fragment


def strip_fences(md: str) -> str:
    return _FENCE.sub("", md).strip()


def _inline(text: str) -> str:
    out = escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", out)
    out = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", out)
    return out


def markdown_to_blocks(md: str) -> list[tuple[str, str]]:
    """``[(kind, html)]`` where kind is ``h1``/``h2``/``h3``/``block``."""
    blocks: list[tuple[str, str]] = []
    para: list[str] = []
    items: list[str] = []
    quote: list[str] = []

    def flush() -> None:
        if para:
            blocks.append(("block", f"<p>{_inline(' '.join(para))}</p>"))
            para.clear()
        if items:
            lis = "".join(f"<li>{_inline(i)}</li>" for i in items)
            blocks.append(("block", f"<ul>{lis}</ul>"))
            items.clear()
        if quote:
            blocks.append(("block", f"<blockquote><p>{_inline(' '.join(quote))}</p></blockquote>"))
            quote.clear()

    for raw in strip_fences(md).splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if m := _HEADING.match(line):
            flush()
            level = len(m.group(1))
            blocks.append((f"h{level}", _inline(m.group(2))))
            continue
        if _HR.match(line):
            flush()
            blocks.append(("block", '<hr class="scene"/>'))
            continue
        if line.startswith(">"):
            if para or items:
                flush()
            quote.append(line.lstrip("> ").strip())
            continue
        if (m := _LIST.match(line)) and not para:
            if quote:
                flush()
            items.append(m.group(1))
            continue
        if items or quote:
            flush()
        para.append(line)
    flush()
    return blocks


def _plain(html_text: str) -> str:
    return re.sub(r"<[^>]+>", "", html_text).replace("&amp;", "&").replace("&lt;", "<")


def markdown_to_chapters(md: str, *, fallback_title: str, max_chars: int = 60_000) -> list[Chapter]:
    blocks = markdown_to_blocks(md)
    split_level = "h1" if any(k == "h1" for k, _ in blocks) else "h2"
    chapters: list[Chapter] = []
    current: Chapter | None = None
    size = 0
    for kind, content in blocks:
        if kind == split_level or current is None or (kind == "block" and size > max_chars):
            if kind == split_level:
                current = Chapter(_plain(content), f"<h1>{content}</h1>")
            else:
                n = len(chapters) + 1
                title = fallback_title if n == 1 else f"{fallback_title} ({n})"
                current = Chapter(title, "")
                if kind != "block":
                    current.body += f"<{kind}>{content}</{kind}>"
                else:
                    current.body += content
            chapters.append(current)
            size = len(current.body)
            continue
        piece = content if kind == "block" else f"<{kind}>{content}</{kind}>"
        current.body += piece
        size += len(piece)
    return [c for c in chapters if _plain(c.body).strip()] or [Chapter(fallback_title, "<p></p>")]


def build_epub(
    path: Path,
    *,
    title: str,
    author: str | None,
    language: str,
    identifier: str,
    chapters: list[Chapter],
    cover: tuple[bytes, str] | None = None,
) -> Path:
    book = epub.EpubBook()
    book.set_identifier(identifier)
    book.set_title(title)
    book.set_language(language)
    if author:
        book.add_author(author)
    css = epub.EpubItem(
        uid="style", file_name="style/book.css", media_type="text/css", content=BOOK_CSS
    )
    book.add_item(css)
    if cover is not None:
        data, ext = cover
        book.set_cover(f"cover.{ext}", data, create_page=True)
    docs = []
    for i, ch in enumerate(chapters, 1):
        doc = epub.EpubHtml(title=ch.title, file_name=f"text/chapter-{i:03d}.xhtml", lang=language)
        doc.content = (
            f"<html><head><title>{escape(ch.title)}</title></head><body>{ch.body}</body></html>"
        )
        doc.add_item(css)
        book.add_item(doc)
        docs.append(doc)
    book.toc = [epub.Link(d.file_name, d.title, f"ch{i}") for i, d in enumerate(docs, 1)]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = (["cover"] if cover is not None else []) + docs
    epub.write_epub(str(path), book)
    return path
