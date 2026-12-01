"""Download a web page, decode it, read its metadata and strip what is never article content.

Everything here works on the page as the server receives it; nothing on it is executed.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import lxml.html
from lxml import etree

from app.services.job_base import JobError
from app.services.metadata.http import FetchError, PoliteClient, ProviderUnavailable
from app.services.sanitizer import decode_text

from .images import drop_decorative
from .urls import host_label

PROVIDER = "web"
HTML_TYPES = ("text/html", "application/xhtml+xml")
ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"


@dataclass
class Page:
    url: str  # after redirects
    html: str


@dataclass
class PageMeta:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    site_name: str | None = None
    published: str | None = None  # YYYY-MM-DD (or YYYY-MM / YYYY)
    language: str | None = None
    description: str | None = None
    lead_image: str | None = None
    canonical: str | None = None


# --- Download ------------------------------------------------------------------------------


def _header(headers: dict[str, str], name: str) -> str:
    for k, v in headers.items():
        if k.lower() == name:
            return v
    return ""


def _kind(content_type: str) -> str:
    return content_type.split(";")[0].strip().lower()


def _charset(content_type: str) -> str | None:
    m = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._:-]+)", content_type, re.I)
    if not m:
        return None
    import codecs

    try:
        return codecs.lookup(m.group(1)).name
    except LookupError:
        return None


def _not_a_page(kind: str, head: bytes) -> JobError | None:
    if kind == "application/pdf" or head.startswith(b"%PDF"):
        return JobError("This link is a PDF, not a web page. Download it and add the file instead.")
    if kind in HTML_TYPES:
        return None
    if kind.startswith("image/"):
        return JobError("This link is an image, not a web page.")
    if kind in ("application/epub+zip",) or head.startswith(b"PK\x03\x04"):
        return JobError(
            "This link is a file, not a web page. Download it and add the file instead."
        )
    sniff = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if sniff.startswith((b"<!doctype html", b"<html", b"<?xml", b"<head", b"<!--")):
        return None
    if kind in ("", "text/plain", "application/octet-stream") and b"<html" in head.lower():
        return None
    return JobError(f"This link is not a web page ({kind or 'unknown type'}).")


def download(
    http: PoliteClient,
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    check: Callable[[], None] | None = None,
) -> Page:
    """Fetch ``url`` into ``dest`` and decode it; failures raise an operator-facing JobError."""
    host = urlsplit(url).hostname or url
    try:
        res = http.download(
            PROVIDER,
            url,
            dest,
            max_bytes=max_bytes,
            interval=1.0,
            headers={"Accept": ACCEPT},
            check=check,
            timeout=30.0,
        )
    except ProviderUnavailable as exc:
        msg = str(exc)
        if re.search(r"\b(401|403|429)\b", msg):
            code = re.search(r"\b(401|403|429)\b", msg).group(1)  # type: ignore[union-attr]
            raise JobError(
                f"The site refused the download ({code}). Paywalled, logged-in and "
                "bot-protected pages can't be clipped."
            ) from exc
        if msg.startswith("HTTP 5"):
            raise JobError(f"{host} answered with an error ({msg}). Try again later.") from exc
        raise JobError(f"Couldn't reach {host} ({msg}).") from exc
    except FetchError as exc:
        msg = str(exc)
        if "larger than" in msg:
            raise JobError(f"The page is too large to clip ({msg.lower()}).") from exc
        if "private network" in msg:
            raise JobError("Pages on a private network can't be clipped.") from exc
        if "resolve" in msg:
            raise JobError(f"Couldn't reach {host} (the name does not resolve).") from exc
        raise JobError(f"Couldn't download the page: {msg}") from exc
    if res.status_code in (404, 410):
        raise JobError(f"Page not found ({res.status_code}).")
    if res.status_code != 200:
        raise JobError(f"Couldn't download the page (HTTP {res.status_code}).")

    data = dest.read_bytes()
    content_type = _header(res.headers, "content-type")
    problem = _not_a_page(_kind(content_type), data[:512])
    if problem is not None:
        raise problem
    return Page(url=res.url, html=decode(data, content_type))


def decode(data: bytes, content_type: str = "") -> str:
    charset = _charset(content_type)
    if charset:
        text = data.decode(charset, "replace")
    else:
        text, _enc = decode_text(data)
    return text.lstrip("﻿")


def parse(html: str) -> lxml.html.HtmlElement:
    # lxml refuses str input that still carries an XML encoding declaration.
    html = re.sub(r"^\s*<\?xml[^>]*\?>", "", html)
    if not html.strip():
        raise JobError("The page is empty.")
    try:
        return lxml.html.document_fromstring(html)
    except (etree.ParserError, ValueError) as exc:
        raise JobError("The page could not be read as HTML.") from exc


def base_url(doc: lxml.html.HtmlElement, page_url: str) -> str:
    base = doc.find(".//base[@href]")
    return urljoin(page_url, base.get("href", "").strip()) if base is not None else page_url


# --- Metadata ------------------------------------------------------------------------------

_ARTICLE_TYPES = {
    "article",
    "newsarticle",
    "blogposting",
    "techarticle",
    "scholarlyarticle",
    "report",
    "analysisnewsarticle",
    "opinionnewsarticle",
    "reportagenewsarticle",
    "backgroundnewsarticle",
    "reviewnewsarticle",
    "socialmediaposting",
    "liveblogposting",
    "posting",
}
_AUTHOR_KEYS = ("citation_author", "author", "article:author", "dc.creator", "parsely-author")
_TITLE_SEPARATORS = re.compile(r"\s+(?:\||-|–|—|·|•|::|»)\s+")


def _clean(text: object, limit: int = 1000) -> str | None:
    if not isinstance(text, str):
        return None
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] or None


def _json_ld_objects(doc: lxml.html.HtmlElement) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []

    def walk(node: object, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            found.append(node)
            if "@graph" in node:
                walk(node["@graph"], depth + 1)

    for script in doc.iter("script"):
        if (script.get("type") or "").strip().lower() != "application/ld+json":
            continue
        try:
            walk(json.loads(script.text or ""))
        except (ValueError, RecursionError):
            continue
    return found


def _types(obj: dict[str, object]) -> set[str]:
    t = obj.get("@type")
    items = t if isinstance(t, list) else [t]
    return {str(x).lower() for x in items if isinstance(x, str)}


def _names(value: object) -> list[str]:
    items = value if isinstance(value, list) else [value]
    out: list[str] = []
    for item in items:
        name = item.get("name") if isinstance(item, dict) else item
        text = _clean(name, 200)
        if text and not text.startswith(("http://", "https://")):
            out.append(text)
    return out


def _image_url(value: object) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        value = value.get("url") or value.get("contentUrl")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.search(r"\b(1[89]\d\d|20\d\d)(?:-(0[1-9]|1[0-2])(?:-([0-2]\d|3[01]))?)?", value)
    if not m:
        return None
    return "-".join(p for p in m.groups() if p)


def _language(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.match(r"\s*([A-Za-z]{2,3})(?:[-_][A-Za-z0-9]+)*\s*$", value)
    return m.group(1).lower() if m else None


def _metas(doc: lxml.html.HtmlElement) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for meta in doc.iter("meta"):
        key = (meta.get("property") or meta.get("name") or meta.get("itemprop") or "").strip()
        value = meta.get("content")
        if key and value and value.strip():
            out.setdefault(key.lower(), []).append(value.strip())
    return out


def _strip_site(title: str, site: str | None) -> str:
    parts = _TITLE_SEPARATORS.split(title)
    if len(parts) < 2:
        return title
    if site:
        folded = site.casefold()
        kept = [p for p in parts if p.casefold() != folded and folded not in p.casefold()]
        if kept and len(kept) < len(parts):
            return " - ".join(kept)
    # "Article title | Site": drop a short last part when the first one is clearly longer.
    if len(parts[-1]) <= 30 and len(" ".join(parts[:-1])) > len(parts[-1]):
        return " - ".join(parts[:-1])
    return title


def read_meta(doc: lxml.html.HtmlElement, page_url: str) -> PageMeta:
    """Title, authors, site, date, language, description, lead image and canonical address.

    Must run before :func:`clean`, which removes the JSON-LD scripts.
    """
    meta = PageMeta()
    base = base_url(doc, page_url)
    article = next(
        (o for o in _json_ld_objects(doc) if _types(o) & _ARTICLE_TYPES),
        None,
    )
    m = _metas(doc)

    def first(*keys: str) -> str | None:
        for k in keys:
            for v in m.get(k, []):
                text = _clean(v)
                if text:
                    return text
        return None

    if article:
        meta.title = _clean(article.get("headline") or article.get("name"), 300)
        meta.authors = _names(article.get("author"))
        meta.published = _date(article.get("datePublished") or article.get("dateCreated"))
        meta.language = _language(article.get("inLanguage"))
        meta.description = _clean(article.get("description"))
        meta.lead_image = _image_url(article.get("image"))
        publisher = article.get("publisher")
        meta.site_name = _names(publisher)[0] if _names(publisher) else None

    meta.site_name = meta.site_name or first("og:site_name", "application-name")
    meta.title = meta.title or first("citation_title", "og:title", "twitter:title")
    if not meta.authors:
        meta.authors = [
            a
            for key in _AUTHOR_KEYS
            for a in m.get(key, [])
            if a.strip() and not a.strip().startswith(("http://", "https://"))
        ][:10]
    meta.published = meta.published or _date(
        first("article:published_time", "citation_publication_date", "date", "dc.date")
    )
    if not meta.published:
        t = doc.find(".//time[@datetime]")
        meta.published = _date(t.get("datetime")) if t is not None else None
    meta.description = meta.description or first("og:description", "description")
    meta.lead_image = meta.lead_image or first("og:image", "og:image:url", "twitter:image")
    meta.language = (
        meta.language
        or _language(doc.get("lang") or doc.get("{http://www.w3.org/XML/1998/namespace}lang"))
        or _language(first("og:locale", "content-language", "language"))
    )

    if not meta.title:
        h1s = [h for h in doc.iter("h1") if h.text_content().strip()]
        title_el = doc.find(".//title")
        if len(h1s) == 1:
            meta.title = _clean(h1s[0].text_content(), 300)
        elif title_el is not None:
            meta.title = _clean(title_el.text_content(), 300)
    if meta.title:
        meta.title = _strip_site(meta.title, meta.site_name)
    meta.site_name = meta.site_name or host_label(page_url)
    meta.authors = list(dict.fromkeys(meta.authors))[:10]

    link = next(
        (
            el
            for el in doc.iter("link")
            if "canonical" in (el.get("rel") or "").lower().split() and el.get("href")
        ),
        None,
    )
    canonical = urljoin(base, link.get("href", "").strip()) if link is not None else None
    if canonical and urlsplit(canonical).scheme in ("http", "https"):
        meta.canonical = canonical
    if meta.lead_image:
        meta.lead_image = urljoin(base, meta.lead_image)
    return meta


# --- Clean-up ------------------------------------------------------------------------------

# Removed with everything inside.
_DROP = {
    "script",
    "style",
    "link",
    "meta",
    "template",
    "button",
    "input",
    "select",
    "textarea",
    "option",
    "object",
    "embed",
    "canvas",
    "svg",
    "dialog",
    "map",
    "track",
    "param",
}
# Heading anchors, "[edit]" links, copy buttons and screen-reader-only labels.
_JUNK_CLASS = re.compile(
    r"(?:^|\s)(?:mw-editsection|editsection|headerlink|anchorjs-link|anchor-link|hash-link|"
    r"heading-anchor|header-anchor|copy-?button|code-copy|sr-only|visually-hidden|"
    r"screen-reader-text|screenreader-only)(?:\s|$)",
    re.I,
)
_VIDEO_HOSTS = ("youtube.com", "youtube-nocookie.com", "youtu.be", "vimeo.com", "dailymotion.com")


def _tex_element(tex: str, display: bool) -> lxml.html.HtmlElement:
    el = lxml.html.Element("pre" if display else "code")
    el.set("class", "tex")
    el.text = tex.strip()
    return el


def _replace(old: lxml.html.HtmlElement, new: lxml.html.HtmlElement) -> None:
    new.tail = old.tail
    parent = old.getparent()
    if parent is not None:
        parent.replace(old, new)


def _classes(el: lxml.html.HtmlElement) -> str:
    return f"{el.get('class') or ''} {el.get('id') or ''}".lower()


def _math_to_tex(doc: lxml.html.HtmlElement) -> None:
    """MathJax/KaTeX/MathML → their TeX source (or alt text) as code: exact, if not pretty."""
    for script in list(doc.iter("script")):
        kind = (script.get("type") or "").lower()
        if kind.startswith("math/tex"):
            _replace(script, _tex_element(script.text or "", "mode=display" in kind))
    for el in list(doc.iter()):
        if not isinstance(el.tag, str) or el.getparent() is None:
            continue
        classes = (el.get("class") or "").split()
        if el.tag == "mjx-container" or "katex-display" in classes or "katex" in classes:
            if any("katex" in (a.get("class") or "").split() for a in el.iterancestors() if a.tag):
                continue
            ann = el.find(".//annotation[@encoding='application/x-tex']")
            math = el.find(".//math")
            tex = (
                ann.text_content()
                if ann is not None
                else (math.get("alttext") or math.text_content() if math is not None else "")
            )
            display = "katex-display" in classes or el.get("display") == "true"
            _replace(el, _tex_element(tex or "", display))
    for math in list(doc.iter("math")):
        if math.getparent() is None:
            continue
        ann = math.find(".//annotation[@encoding='application/x-tex']")
        tex = ann.text_content() if ann is not None else math.get("alttext") or math.text_content()
        _replace(math, _tex_element(tex or "", math.get("display") == "block"))


def _embed_link(el: lxml.html.HtmlElement, base: str, kind: str) -> lxml.html.HtmlElement | None:
    src = el.get("src") or el.get("data-src")
    if not src:
        source = el.find(".//source[@src]")
        src = source.get("src") if source is not None else None
    if not src:
        return None
    url = urljoin(base, src.strip())
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if kind == "Video" and el.tag == "iframe":
        if not any(host == h or host.endswith("." + h) for h in _VIDEO_HOSTS):
            return None
        m = re.match(r"/embed/([A-Za-z0-9_-]{6,})", parts.path)
        if "youtube" in host and m:
            url = f"https://www.youtube.com/watch?v={m.group(1)}"
        elif "vimeo" in host and (m := re.match(r"/video/(\d+)", parts.path)):
            url = f"https://vimeo.com/{m.group(1)}"
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    p = lxml.html.Element("p")
    p.set("class", "embed")
    p.text = f"{kind}: "
    a = lxml.html.SubElement(p, "a", href=url)
    a.text = _clean(el.get("title"), 200) or url
    return p


def _unwrap_noscript(doc: lxml.html.HtmlElement) -> None:
    """Lazy-loading pages often put the real ``<img>`` in ``<noscript>``: use it."""
    for ns in list(doc.iter("noscript")):
        if ns.getparent() is None:
            continue
        imgs = list(ns.iter("img"))
        if not imgs and "<img" in (ns.text or ""):
            try:
                frag = lxml.html.fragment_fromstring(ns.text or "", create_parent="div")
                imgs = list(frag.iter("img"))
            except (etree.ParserError, ValueError):
                imgs = []
        if not imgs:
            ns.drop_tree()
            continue
        # Drop the placeholder image right before the <noscript>, if any.
        prev = ns.getprevious()
        if prev is not None and (
            prev.tag == "img"
            or (
                prev.tag in ("picture", "span", "div")
                and len(prev) <= 3
                and any(True for _ in prev.iter("img"))
                and not prev.text_content().strip()
            )
        ):
            prev.drop_tree()
        for img in imgs:
            img.tail = None
            ns.addprevious(img)
        ns.drop_tree()


# A <div> styled as code (Tailwind's ``font-mono``/``whitespace-pre``, or an inline style): a
# terminal transcript or console output that isn't marked up as <pre>.
_PRE_CLASS = re.compile(
    r"(?:^|\s)(?:font-mono|whitespace-pre(?:-wrap|-line)?|terminal|console)(?:\s|$)"
)
_PRE_STYLE = re.compile(r"white-space\s*:\s*pre|font-family\s*:[^;]*mono", re.I)
_LINE_TAGS = {"div", "p", "li", "section"}


def _pre_like(doc: lxml.html.HtmlElement) -> None:
    for el in list(doc.iter("div", "section")):
        if el.getparent() is None or next(el.iter("pre", "img", "table"), None) is not None:
            continue
        if not (
            _PRE_CLASS.search(el.get("class") or "") or _PRE_STYLE.search(el.get("style") or "")
        ):
            continue
        if any(_PRE_CLASS.search(a.get("class") or "") for a in el.iterancestors()):
            continue  # the outermost one becomes the block
        lines = [c for c in el if isinstance(c.tag, str) and c.tag in _LINE_TAGS]
        if lines:
            # One child block per line; HTML formatting between them is not content.
            text = "\n".join(c.text_content().rstrip("\n") for c in lines)
        else:
            text = el.text_content().strip("\n")
        if not text.strip():
            continue
        pre = lxml.html.Element("pre")
        pre.text = text
        _replace(el, pre)


def clean(doc: lxml.html.HtmlElement, page_url: str) -> lxml.html.HtmlElement:
    """Strip scripts, forms, hidden elements and embeds from ``doc``; return its ``<body>``."""
    base = base_url(doc, page_url)
    for node in list(doc.iter(etree.Comment, etree.ProcessingInstruction)):
        parent = node.getparent()
        if parent is not None:
            tail = node.tail
            prev = node.getprevious()
            parent.remove(node)
            if tail:
                if prev is not None:
                    prev.tail = (prev.tail or "") + tail
                else:
                    parent.text = (parent.text or "") + tail
    _math_to_tex(doc)
    _pre_like(doc)
    _unwrap_noscript(doc)
    for el in list(doc.iter("iframe", "video", "audio")):
        if el.getparent() is None:
            continue
        link = _embed_link(el, base, "Audio" if el.tag == "audio" else "Video")
        if link is not None:
            _replace(el, link)
        else:
            el.drop_tree()
    for el in list(doc.iter()):
        if not isinstance(el.tag, str) or el.getparent() is None:
            continue
        tag = el.tag.lower()
        if tag in _DROP or ":" in tag:  # namespaced widgets: fb:like, g:plusone, …
            el.drop_tree()
            continue
        # An inline ``visibility:hidden``/``display:none`` is not a reason: pages ship content
        # hidden for scroll-in animations and collapsed accordions, and scripts reveal it.
        if el.get("hidden") is not None or _JUNK_CLASS.search(el.get("class") or ""):
            el.drop_tree()
            continue
        # aria-hidden marks decoration (icons, "¶" anchors, visual duplicates); images stay.
        if (el.get("aria-hidden") or "").lower() == "true" and next(el.iter("img"), None) is None:
            el.drop_tree()
            continue
        if tag in ("form", "fieldset", "label"):
            el.drop_tag()  # ASP.NET pages wrap the whole page in a <form>
    body = doc.find(".//body")
    if body is None:
        body = doc
    drop_decorative(body, base)
    return body
