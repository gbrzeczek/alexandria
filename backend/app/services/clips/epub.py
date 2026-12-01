"""Pack a clipped article into an EPUB 3 (with NCX): title page, the article, its links."""

import copy
import uuid
from dataclasses import dataclass, field
from datetime import date
from html import escape
from pathlib import Path

import lxml.html
from ebooklib import epub

from .assemble import Article, headings, to_xhtml
from .images import ImageFile

# Kindle KFX normalizes the font size of the majority of a book's text to 1em (so shrinking <pre>
# would blow up body prose on code-heavy articles) and honors the reader's Aa line spacing only
# when body/paragraph line-height is left unset.
CSS = """\
body { margin: 0 4%; }
h1, h2, h3, h4 { line-height: 1.25; page-break-after: avoid; }
h2 { margin: 1.4em 0 .5em; }
h3, h4 { margin: 1.2em 0 .4em; }
p { margin: 0 0 .55em; text-indent: 0; }
ul, ol { margin: .5em 0 .6em; padding-left: 1.4em; }
li { margin: 0 0 .2em; }
blockquote { margin: .8em 1.5em; font-style: italic; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; word-wrap: break-word;
      font-family: monospace; font-size: 1em; line-height: 1.35; tab-size: 4; -moz-tab-size: 4;
      margin: .4em 0 1em; padding: .5em .6em; border-left: 2px solid #ccc; }
code, kbd, samp { font-family: monospace; font-size: .9em; }
pre code { font-size: 1em; }
p.code-lang { font-family: sans-serif; font-size: .7em; text-transform: uppercase;
              letter-spacing: .06em; color: #666; margin: 1em 0 0; text-indent: 0; }
figure { margin: 1em 0; text-align: center; }
img { max-width: 100%; height: auto; }
figcaption { font-size: .85em; font-style: italic; margin-top: .3em; }
table { border-collapse: collapse; margin: 1em 0; font-size: .9em; }
th, td { border: 1px solid #bbb; padding: .2em .4em; vertical-align: top; }
th { font-weight: bold; }
em.img-missing { color: #666; }
p.embed { font-style: italic; margin: .6em 0; text-indent: 0; }
.title-page { text-align: center; margin-top: 18%; }
.title-page h1 { font-size: 1.8em; margin: 0 0 .8em; }
.title-page p { margin: 0 0 .4em; text-indent: 0; }
.title-page .author { font-size: 1.15em; }
.title-page .meta, .title-page .source { font-size: .85em; color: #555; }
.title-page .source { margin-top: 2.5em; overflow-wrap: anywhere; word-wrap: break-word; }
ol.links li { margin-bottom: .5em; overflow-wrap: anywhere; word-wrap: break-word; }
ol.links .url { font-size: .85em; }
"""

SPLIT_CHARS = 60_000


@dataclass
class ClipInfo:
    title: str
    authors: list[str]
    site: str | None
    published: str | None
    language: str
    description: str | None
    url: str
    clipped_on: date
    images: list[ImageFile] = field(default_factory=list)


def _long_date(value: str | date) -> str:
    if isinstance(value, date):
        d = value
    else:
        parts = [int(p) for p in value.split("-")]
        if len(parts) == 1:
            return str(parts[0])
        if len(parts) == 2:
            return date(parts[0], parts[1], 1).strftime("%B %Y")
        d = date(parts[0], parts[1], parts[2])
    return f"{d.day} {d.strftime('%B %Y')}"


def _title_page(info: ClipInfo) -> str:
    rows = [f"<h1>{escape(info.title)}</h1>"]
    if info.authors:
        rows.append(f'<p class="author">{escape(", ".join(info.authors))}</p>')
    meta = " · ".join(
        x for x in (info.site, _long_date(info.published) if info.published else None) if x
    )
    if meta:
        rows.append(f'<p class="meta">{escape(meta)}</p>')
    rows.append(
        f'<p class="source"><a href="{escape(info.url)}">{escape(info.url)}</a></p>'
        f'<p class="meta">Clipped on {escape(_long_date(info.clipped_on))}</p>'
    )
    return f'<div class="title-page">{"".join(rows)}</div>'


def _links_page(links: list[tuple[str, str]]) -> str:
    items = []
    for url, text in links:
        label = escape(text) + "<br/>" if text and text != url else ""
        items.append(f'<li>{label}<a class="url" href="{escape(url)}">{escape(url)}</a></li>')
    return f'<h2>Links</h2><ol class="links">{"".join(items)}</ol>'


def _split(root: lxml.html.HtmlElement) -> list[lxml.html.HtmlElement]:
    """One part, or one per ``<h2>`` section when the article is very long."""
    text = len(root.text_content())
    if text <= SPLIT_CHARS or len(headings(root)) < 2:
        return [root]
    parts: list[lxml.html.HtmlElement] = [lxml.html.Element("div")]
    for child in list(root):
        if child.tag == "h2" and len(parts[-1]):
            parts.append(lxml.html.Element("div"))
        parts[-1].append(child)
    return parts


def _relink(parts: list[lxml.html.HtmlElement], names: list[str]) -> None:
    """In-page links that now point into another part get that part's file name."""
    where: dict[str, int] = {}
    for i, part in enumerate(parts):
        for el in part.iter():
            if isinstance(el.tag, str) and el.get("id"):
                where.setdefault(el.get("id"), i)
    for i, part in enumerate(parts):
        for a in part.iter("a"):
            href = a.get("href") or ""
            if href.startswith("#") and where.get(href[1:], i) != i:
                a.set("href", f"{names[where[href[1:]]]}{href}")


def build(path: Path, article: Article, info: ClipInfo) -> Path:
    book = epub.EpubBook()
    book.set_identifier(f"urn:uuid:{uuid.uuid4()}")
    book.set_title(info.title)
    book.set_language(info.language)
    for author in info.authors:
        book.add_author(author)
    if info.site:
        book.add_metadata("DC", "publisher", info.site)
    if info.published:
        book.add_metadata("DC", "date", info.published)
    if info.description:
        book.add_metadata("DC", "description", info.description)
    book.add_metadata("DC", "source", info.url)

    css = epub.EpubItem(uid="style", file_name="style/clip.css", media_type="text/css", content=CSS)
    book.add_item(css)
    for i, img in enumerate(info.images, 1):
        book.add_item(
            epub.EpubImage(
                uid=f"img{i}",
                file_name=f"images/{img.name}",
                media_type=img.media_type,
                content=img.data,
            )
        )

    def page(name: str, title: str, body: str) -> epub.EpubHtml:
        doc = epub.EpubHtml(title=title, file_name=name, lang=info.language)
        doc.content = f"<html><head><title>{escape(title)}</title></head><body>{body}</body></html>"
        doc.add_item(css)
        book.add_item(doc)
        return doc

    # Pages sit next to style/ and images/: ebooklib writes the stylesheet link verbatim, so a
    # page in a subfolder would point at a file that isn't there.
    title_doc = page("title.xhtml", info.title, _title_page(info))
    root = copy.deepcopy(article.root)
    parts = _split(root)
    names = [f"part-{i:03d}.xhtml" for i in range(1, len(parts) + 1)]
    _relink(parts, names)

    toc: list[object] = []
    docs = []
    for i, (part, name) in enumerate(zip(parts, names, strict=True)):
        heads = headings(part)
        if len(parts) > 1 and i > 0 and heads:
            label = heads[0].text_content().strip()
        else:
            label = info.title
        anchors = []
        for n, h in enumerate(heads if len(parts) == 1 else [], 1):
            hid = h.get("id") or f"section-{n}"
            h.set("id", hid)
            anchors.append(epub.Link(f"{name}#{hid}", h.text_content().strip()[:200], hid))
        doc = page(name, label, to_xhtml(part))
        docs.append(doc)
        if len(anchors) >= 2:
            toc.append((epub.Section(label, name), anchors))
        else:
            toc.append(epub.Link(name, label, f"part{i + 1}"))
    spine = [title_doc, *docs]
    if article.links:
        links_doc = page("links.xhtml", "Links", _links_page(article.links))
        spine.append(links_doc)
        toc.append(epub.Link("links.xhtml", "Links", "links"))

    book.toc = toc
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = spine
    epub.write_epub(str(path), book)
    return path
