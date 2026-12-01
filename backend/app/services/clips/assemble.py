"""Build the article from the kept blocks: the page's own nodes, cleaned for an e-reader.

Text is never rewritten. What changes: code blocks keep their exact text but lose highlighting
markup, attributes are reduced to the few an e-reader needs, unknown tags are unwrapped, relative
links and images are resolved, and in-page links survive only if their target was kept.
"""

import copy
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import lxml.html
from lxml import etree

from .blocks import Block
from .images import ImageFile, best_url

ALLOWED = frozenset(
    {
        "p",
        "div",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "code",
        "kbd",
        "samp",
        "var",
        "blockquote",
        "q",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "caption",
        "figure",
        "figcaption",
        "img",
        "a",
        "em",
        "strong",
        "i",
        "b",
        "u",
        "s",
        "del",
        "ins",
        "sub",
        "sup",
        "small",
        "mark",
        "abbr",
        "cite",
        "dfn",
        "br",
        "hr",
        "address",
    }
)
# Containers that become a plain <div>; anything else outside ALLOWED is unwrapped.
_AS_DIV = frozenset(
    {
        "section",
        "article",
        "aside",
        "main",
        "header",
        "footer",
        "nav",
        "details",
        "center",
        "summary",
    }
)
_RENAME = {"tt": "code", "strike": "s", "h1": "h2"}
_ATTRS = {
    "a": {"href", "id"},
    "img": {"src", "alt", "data-alx-url"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
    "ol": {"start", "reversed"},
    "abbr": {"title"},
    "pre": {"class"},
    "code": {"class"},
    "p": {"class"},
}
_KEEP_ANY = {"id", "lang", "dir"}
_OWN_CLASSES = (None, "code", "tex", "code-lang", "embed")
_GUTTER = re.compile(
    r"(^|[\s_-])(linenos?|line-?numbers?|lineno|gutter|blob-num|line-num|ln-num|hljs-ln-n)($|[\s_-])",
    re.I,
)
_CODE_CELL = re.compile(r"code|line|blob|src|source", re.I)
_LANG = re.compile(r"(?:^|\s)(?:language|lang|highlight-source|highlight)-([A-Za-z0-9+#._-]{1,24})")
_WS = re.compile(r"\s+")


@dataclass
class Article:
    root: lxml.html.HtmlElement  # a <div> holding the article
    image_urls: list[str] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)  # (url, text) in first-use order


def _text(el: lxml.html.HtmlElement) -> str:
    return _WS.sub(" ", el.text_content()).strip()


def _strip_fragment(url: str) -> str:
    parts = urlsplit(url)
    netloc = (parts.netloc or "").lower()
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def _replace_with(old: lxml.html.HtmlElement, new: lxml.html.HtmlElement) -> None:
    new.tail = old.tail
    parent = old.getparent()
    if parent is not None:
        parent.replace(old, new)


def _lang_of(el: lxml.html.HtmlElement) -> str | None:
    for node in [el, *el.iterdescendants("code")][:3]:
        m = _LANG.search(node.get("class") or "")
        if m and m.group(1).lower() not in ("none", "plaintext", "text", "nohighlight"):
            return m.group(1).lower()
    for anc in list(el.iterancestors())[:2]:
        m = _LANG.search(anc.get("class") or "")
        if m:
            return m.group(1).lower()
    return None


def _code_tables(root: lxml.html.HtmlElement) -> None:
    """Line-numbered code tables (Pygments ``highlighttable``, GitHub blobs) → one ``<pre>``."""
    for table in list(root.iter("table")):
        if table.getparent() is None:
            continue
        cells = list(table.iter("td", "th"))
        gutters = [c for c in cells if _GUTTER.search(c.get("class") or "")]
        rest = [c for c in cells if c not in gutters]
        if not rest:
            continue
        rows = [r for r in table.iter("tr")]
        one_per_row = all(sum(1 for c in r if c in rest) <= 1 for r in rows)
        has_pre = any(True for c in rest for _ in c.iter("pre"))
        code_cells = all(_CODE_CELL.search(c.get("class") or "") for c in rest)
        if not one_per_row or not (has_pre or (gutters and code_cells)):
            continue
        lang = _lang_of(table)
        for g in gutters:
            g.drop_tree()
        if has_pre:
            text = "\n".join(p.text_content().rstrip("\n") for c in rest for p in c.iter("pre"))
        else:
            text = "\n".join(c.text_content().rstrip("\n") for c in rest)
        pre = lxml.html.Element("pre")
        if lang:
            pre.set("data-lang", lang)
        pre.text = text
        _replace_with(table, pre)


def _code_blocks(root: lxml.html.HtmlElement) -> None:
    for pre in list(root.iter("pre")):
        if pre.getparent() is None:
            continue
        tex = "tex" in (pre.get("class") or "").split()
        lang = pre.get("data-lang") or (None if tex else _lang_of(pre))
        for g in [d for d in pre.iterdescendants() if _GUTTER.search(d.get("class") or "")]:
            g.drop_tree()
        text = pre.text_content().replace("\r\n", "\n").strip("\n")
        for child in list(pre):
            pre.remove(child)
        for attr in list(pre.attrib):
            del pre.attrib[attr]
        pre.text = text
        pre.set("class", "tex" if tex else "code")
        if lang:
            label = lxml.html.Element("p")
            label.set("class", "code-lang")
            label.text = lang
            pre.addprevious(label)


def _images(root: lxml.html.HtmlElement, base: str, article: Article) -> None:
    for img in list(root.iter("img")):
        url = best_url(img, base)
        w, h = (img.get("width") or "").strip(), (img.get("height") or "").strip()
        if w.isdigit() and h.isdigit() and int(w) <= 2 and int(h) <= 2:
            url = None  # a tracking pixel, declared as such
        if url is None:
            img.drop_tree()
            continue
        img.set("data-alx-url", url)
        article.image_urls.append(url)
    for picture in list(root.iter("picture")):
        for source in list(picture.iter("source")):
            source.drop_tag()  # keeps the <img> lxml nested inside it
        picture.drop_tag()


def _links(root: lxml.html.HtmlElement, base: str, page_url: str, article: Article) -> None:
    ids = {x for x in (el.get("id") for el in root.iter()) if x}
    for a in root.iter("a"):
        if a.get("name") and not a.get("id"):
            a.set("id", a.get("name"))
            ids.add(a.get("name"))
    page = _strip_fragment(page_url)
    seen: dict[str, str] = {}
    for a in list(root.iter("a")):
        href = (a.get("href") or "").strip()
        if href and not href.startswith("#"):
            full = urljoin(base, href)
            parts = urlsplit(full)
            same_page = _strip_fragment(full) == page
            if parts.scheme in ("http", "https") and same_page and parts.fragment:
                href = "#" + parts.fragment
            elif parts.scheme in ("http", "https", "mailto"):
                href = full
            else:
                href = ""
        if href.startswith("#"):
            if href[1:] in ids:
                a.set("href", href)
            else:
                a.attrib.pop("href", None)
        elif href and _strip_fragment(href) != page:
            a.set("href", href)
            text = _text(a)
            if href.startswith("http") and href not in seen:
                seen[href] = text
        else:
            a.attrib.pop("href", None)
        if a.get("href") is None and a.get("id") is None:
            a.drop_tag()
    article.links = list(seen.items())


def _tidy(root: lxml.html.HtmlElement) -> None:
    referenced = {
        a.get("href", "")[1:] for a in root.iter("a") if (a.get("href") or "").startswith("#")
    }
    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            continue
        if el is root:
            continue
        tag = _RENAME.get(el.tag.lower(), el.tag.lower())
        if tag in _AS_DIV:
            tag = "div"
        if tag not in ALLOWED:
            el.drop_tag()
            continue
        el.tag = tag
        allowed = _ATTRS.get(tag, set())
        for attr in list(el.attrib):
            if attr in allowed or (attr in _KEEP_ANY and attr != "id"):
                continue
            if attr == "id" and el.get("id") in referenced:
                continue
            del el.attrib[attr]
        if tag in ("pre", "code", "p") and el.get("class") not in _OWN_CLASSES:
            del el.attrib["class"]
    # Empty wrappers left behind by removed widgets.
    for el in reversed(list(root.iter("p", "div", "figure", "span", "li", "blockquote"))):
        if el is root or el.getparent() is None:
            continue
        if not _text(el) and not any(True for _ in el.iter("img", "hr", "pre", "br")):
            el.drop_tree()


def _drop_title_heading(root: lxml.html.HtmlElement, title: str | None) -> None:
    """The title page carries the title; a matching heading at the top would repeat it."""
    if not title:
        return
    folded = _WS.sub(" ", title).strip().casefold()
    for el in list(root)[:4]:
        if el.tag in ("h1", "h2") and _text(el).casefold() == folded:
            el.drop_tree()
            return


def build(blocks: list[Block], *, base: str, page_url: str, title: str | None) -> Article:
    """Copy the kept blocks into a fresh tree and clean it (images are filled in later)."""
    root = lxml.html.Element("div")
    for b in blocks:
        if b.candidate:
            node = copy.deepcopy(b.el)
            node.tail = None
            if b.kind == "img" or (b.el.tag == "p" and "alx-loose" in (b.el.get("class") or "")):
                node.attrib.pop("class", None)
            root.append(node)
    article = Article(root)
    _drop_title_heading(root, title)
    _code_tables(root)
    _code_blocks(root)
    _images(root, base, article)
    _links(root, base, page_url, article)
    _tidy(root)
    return article


def place_images(article: Article, files: dict[str, ImageFile | str], href_prefix: str) -> int:
    """Point each ``<img>`` at its file, or replace it with its alt text. Returns images placed."""
    placed = 0
    for img in list(article.root.iter("img")):
        url = img.attrib.pop("data-alx-url", None)
        got = files.get(url or "")
        if isinstance(got, ImageFile):
            img.set("src", href_prefix + got.name)
            img.set("alt", (img.get("alt") or "").strip())
            placed += 1
            continue
        alt = (img.get("alt") or "").strip()
        if got == "" or not alt:  # a tracking pixel or icon, or nothing to say instead
            img.drop_tree()
            continue
        em = lxml.html.Element("em")
        em.set("class", "img-missing")
        em.text = f"[Image: {alt}]"
        _replace_with(img, em)
    for fig in list(article.root.iter("figure")):
        if not any(True for _ in fig.iter("img", "pre", "table", "em")) and not _text(fig):
            fig.drop_tree()
    return placed


def text_length(article: Article) -> int:
    return len(_text(article.root))


def headings(root: lxml.html.HtmlElement) -> list[lxml.html.HtmlElement]:
    return [el for el in root if el.tag == "h2" and _text(el)]


def to_xhtml(el: lxml.html.HtmlElement) -> str:
    """Serialise the children of ``el`` as XHTML (for the chapter body)."""
    out = [etree.tostring(child, method="xml", encoding="unicode", with_tail=True) for child in el]
    return (_escape(el.text) if el.text else "") + "".join(out)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
