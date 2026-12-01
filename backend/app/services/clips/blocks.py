"""Split a page into numbered blocks and mark the ones that look like the article.

A block is a leaf-level block element (paragraph, heading, list, code block, table, figure, …) in
document order. Inline content sitting loose in a container next to blocks is wrapped into a
paragraph first, so every piece of text belongs to exactly one block. The article is chosen with
the classic readability heuristic (score containers by the paragraphs inside them, weighted by
class names and link density), then widened to whatever its text points at (footnotes, figures).
The AI step (Milestone 7b) chooses among these same blocks.
"""

import re
from dataclasses import dataclass

import lxml.html

# Never split: each is one block with everything inside it.
BLOCK_TAGS = frozenset(
    {
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "blockquote",
        "ul",
        "ol",
        "dl",
        "table",
        "figure",
        "hr",
        "address",
    }
)
INLINE_TAGS = frozenset(
    {
        "a",
        "abbr",
        "b",
        "bdi",
        "bdo",
        "br",
        "cite",
        "code",
        "data",
        "del",
        "dfn",
        "em",
        "font",
        "i",
        "img",
        "ins",
        "kbd",
        "mark",
        "picture",
        "q",
        "s",
        "samp",
        "small",
        "source",
        "span",
        "strike",
        "strong",
        "sub",
        "sup",
        "time",
        "tt",
        "u",
        "var",
        "wbr",
        "big",
        "nobr",
    }
)
HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

_POSITIVE = re.compile(
    r"article|body|content|entry|hentry|h-entry|main|page|post|text|blog|story|prose|markdown|"
    r"chapter|essay",
    re.I,
)
_NEGATIVE = re.compile(
    r"comment|com-|contact|foot(?!note)|masthead|media-credit|meta|outbrain|taboola|promo|"
    r"related|scroll|share|shoutbox|sidebar|skyscraper|sponsor|shopping|tags|tool|widget|"
    r"social|newsletter|subscribe|signup|cookie|consent|banner|popup|modal|breadcrumb|"
    r"pagination|pager|nav|menu|header|advert|\bads?\b|ad-|recirc|recommend|author-bio|byline-bio",
    re.I,
)
# Inside the article, these mark a widget rather than content.
_WIDGET = re.compile(
    r"share|social|related|newsletter|subscribe|signup|promo|advert|\bads?\b|ad-slot|ad-container|"
    r"sponsor|recirc|recommend|outbrain|taboola|cookie|consent|popup|modal|comment|toolbar|"
    r"read-?more|more-stories|paywall|navbox|catlinks|printfooter",
    re.I,
)
NOTES = re.compile(
    r"footnote|endnote|references|reflist|citations|bibliography|\bnotes?\b|sources", re.I
)
_WS = re.compile(r"\s+")


@dataclass
class Block:
    id: int
    el: lxml.html.HtmlElement
    kind: str  # tag name, or "img" for a paragraph holding only images
    text: str
    link_chars: int
    images: int
    candidate: bool = False

    @property
    def chars(self) -> int:
        return len(self.text)

    @property
    def link_density(self) -> float:
        return self.link_chars / self.chars if self.chars else 0.0


def _tag(el: object) -> str:
    tag = getattr(el, "tag", None)
    return tag.lower() if isinstance(tag, str) else ""


def _text(el: lxml.html.HtmlElement) -> str:
    return _WS.sub(" ", el.text_content()).strip()


def _classes(el: lxml.html.HtmlElement) -> str:
    return f"{el.get('class') or ''} {el.get('id') or ''} {el.get('role') or ''}"


def _is_inline(el: lxml.html.HtmlElement) -> bool:
    tag = _tag(el)
    if tag not in INLINE_TAGS:
        return False
    return not any(_tag(d) not in INLINE_TAGS for d in el.iterdescendants() if _tag(d))


def _has_block_child(el: lxml.html.HtmlElement) -> bool:
    return any(_tag(c) and not _is_inline(c) for c in el)


def _wrap_loose(container: lxml.html.HtmlElement) -> None:
    """Wrap runs of inline content (text, links, images) between blocks into ``<p>``."""
    items: list[object] = []
    if container.text:
        items.append(container.text)
    for child in list(container):
        tail = child.tail
        child.tail = None
        items.append(child)
        if tail:
            items.append(tail)
    if not any(
        (isinstance(it, str) and it.strip()) or (not isinstance(it, str) and _is_inline(it))
        for it in items
    ):
        container.text = None  # only whitespace between blocks: nothing to wrap
        return
    container.text = None
    for child in list(container):
        container.remove(child)
    para: lxml.html.HtmlElement | None = None
    for it in items:
        if isinstance(it, str) or _tag(it) == "" or _is_inline(it):
            if isinstance(it, str) and para is None and not it.strip():
                continue
            if para is None:
                para = lxml.html.Element("p")
                para.set("class", "alx-loose")
                container.append(para)
            if isinstance(it, str):
                last = para[-1] if len(para) else None
                if last is not None:
                    last.tail = (last.tail or "") + it
                else:
                    para.text = (para.text or "") + it
            else:
                para.append(it)
        else:
            para = None
            container.append(it)


def segment(body: lxml.html.HtmlElement) -> list[Block]:
    """Number the page's blocks in document order (wrapping loose inline content first)."""
    blocks: list[Block] = []

    def add(el: lxml.html.HtmlElement) -> None:
        text = _text(el)
        images = sum(1 for _ in el.iter("img"))
        if not text and not images and _tag(el) != "hr":
            return
        links = sum(len(_text(a)) for a in el.iter("a"))
        kind = _tag(el)
        if kind not in BLOCK_TAGS:
            kind = "p"
        if images and not text and kind in ("p", "div"):
            kind = "img"
        blocks.append(Block(len(blocks), el, kind, text, min(links, len(text)), images))

    def visit(container: lxml.html.HtmlElement) -> None:
        if _has_block_child(container):
            _wrap_loose(container)
        for child in list(container):
            tag = _tag(child)
            if not tag:
                continue
            if tag in BLOCK_TAGS:
                add(child)
            elif _has_block_child(child):
                visit(child)
            else:
                add(child)

    if _has_block_child(body):
        visit(body)
    else:
        add(body)
    return blocks


# --- Readability ---------------------------------------------------------------------------


def _class_weight(el: lxml.html.HtmlElement) -> float:
    names = _classes(el)
    if not names.strip():
        return 0.0
    weight = 0.0
    if _NEGATIVE.search(names):
        weight -= 25
    if _POSITIVE.search(names):
        weight += 25
    return weight


_TAG_WEIGHT = {
    "article": 10,
    "main": 8,
    "div": 5,
    "section": 3,
    "pre": 3,
    "td": 3,
    "blockquote": 3,
    "address": -3,
    "ol": -3,
    "ul": -3,
    "dl": -3,
    "dd": -3,
    "dt": -3,
    "li": -3,
    "form": -3,
    "aside": -15,
    "nav": -25,
    "footer": -20,
    "header": -10,
    "th": -5,
}


def _link_density(el: lxml.html.HtmlElement) -> float:
    text = len(_text(el))
    if not text:
        return 0.0
    return min(1.0, sum(len(_text(a)) for a in el.iter("a")) / text)


def _ancestors(el: lxml.html.HtmlElement, stop: lxml.html.HtmlElement) -> list:
    out = []
    for a in el.iterancestors():
        out.append(a)
        if a is stop:
            break
    return out


def mark_candidate(body: lxml.html.HtmlElement, blocks: list[Block]) -> None:
    """Set ``candidate`` on the blocks readability takes for the article."""
    if not blocks:
        return
    scores: dict[lxml.html.HtmlElement, float] = {}
    for b in blocks:
        if b.kind not in ("p", "pre", "blockquote") or b.chars < 25:
            continue
        score = 1 + b.text.count(",") + b.text.count("，") + min(b.chars // 100, 3)
        for level, anc in enumerate(_ancestors(b.el, body)[:3]):
            if anc not in scores:
                scores[anc] = _TAG_WEIGHT.get(_tag(anc), 0) + _class_weight(anc)
            scores[anc] += score / (1, 2, 3)[level] if level < 2 else score / (level * 3)
    if not scores:
        for b in blocks:
            b.candidate = b.kind != "hr" or b.id not in (0, len(blocks) - 1)
        return
    final = {el: s * (1 - _link_density(el)) for el, s in scores.items()}
    top = max(final, key=lambda el: final[el])
    top_score = final[top]

    included = {top}
    parent = top.getparent()
    if parent is not None and top is not body:
        threshold = max(10.0, top_score * 0.2)
        for sib in parent:
            if sib is top or not _tag(sib):
                continue
            same_class = sib.get("class") and sib.get("class") == top.get("class")
            bonus = top_score * 0.2 if same_class else 0
            if final.get(sib, 0) + bonus >= threshold:
                included.add(sib)
            elif _tag(sib) == "p":
                text = _text(sib)
                density = _link_density(sib)
                if (len(text) > 80 and density < 0.25) or (
                    0 < len(text) <= 80 and density == 0 and re.search(r"\.( |$)", text)
                ):
                    included.add(sib)

    def inside(el: lxml.html.HtmlElement) -> bool:
        return el in included or any(a in included for a in el.iterancestors())

    def in_widget(el: lxml.html.HtmlElement) -> bool:
        for a in [el, *el.iterancestors()]:
            if a in included or a is body:
                return False
            names = _classes(a)
            if _WIDGET.search(names) and not NOTES.search(names):
                return True
            if _tag(a) in ("aside", "nav", "footer"):
                return True
        return False

    for b in blocks:
        if not inside(b.el) or in_widget(b.el):
            continue
        # Short, link-heavy lists and lines are navigation ("Tags: a, b, c", "Share on …").
        # A paragraph needs a higher share: "Read more in the docs, or see my last post." is text.
        limit = 0.75 if b.kind == "p" else 0.5
        if (
            b.kind in ("ul", "ol", "p", "dl")
            and b.link_density > limit
            and b.chars < 300
            and not NOTES.search(_classes(b.el))
        ):
            continue
        b.candidate = True

    _add_referenced(blocks)
    _add_back_matter(blocks)


# Sections that end an article but often sit outside its container: kept when they follow it.
BACK_MATTER = re.compile(
    r"^(?:authors?\s*(?:&|and)\s*)?acknowledge?ments?$|^acknowledge?ments?$|^credits$|"
    r"^about the authors?$|^footnotes$|^(?:end)?notes$|^references$|^bibliography$|"
    r"^sources$|^further reading$|^citations?$|^podziękowania$|^przypisy$|^bibliografia$",
    re.I,
)
_LEVEL = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def _in_site_chrome(el: lxml.html.HtmlElement) -> bool:
    return any(_tag(a) in ("footer", "nav", "aside") for a in [el, *el.iterancestors()])


def _add_back_matter(blocks: list[Block]) -> None:
    """Acknowledgements, references and the like right after the article belong to it."""
    kept = [b.id for b in blocks if b.candidate]
    if not kept:
        return
    i = max(kept) + 1
    gap = 0
    while i < len(blocks) and gap <= 2:
        b = blocks[i]
        if b.kind in _LEVEL and BACK_MATTER.match(b.text.strip(" :")) and not _in_site_chrome(b.el):
            level = _LEVEL[b.kind]
            b.candidate = True
            i += 1
            while i < len(blocks):
                nxt = blocks[i]
                if nxt.kind in _LEVEL and (
                    _LEVEL[nxt.kind] <= level or not BACK_MATTER.match(nxt.text.strip(" :"))
                ):
                    break  # the next section, or a footer heading that only looks nested
                if _in_site_chrome(nxt.el):
                    break
                if (
                    nxt.link_density > 0.5
                    and nxt.chars < 300
                    and not NOTES.search(_classes(nxt.el))
                ):
                    break
                nxt.candidate = True
                i += 1
            gap = 0
            continue
        if b.candidate:
            gap = 0
        else:
            gap += 1
        i += 1


def _ids_in(el: lxml.html.HtmlElement) -> set[str]:
    return {x for x in (d.get("id") or d.get("name") for d in el.iter()) if x}


def _add_referenced(blocks: list[Block]) -> None:
    """Keep notes and figures the kept text links to (``href="#fn1"``), wherever they sit."""
    targets: set[str] = set()
    for b in blocks:
        if b.candidate:
            for a in b.el.iter("a"):
                href = (a.get("href") or "").strip()
                if href.startswith("#") and len(href) > 1:
                    targets.add(href[1:])
    if not targets:
        return
    for b in blocks:
        if not b.candidate and _ids_in(b.el) & targets:
            b.candidate = True


def kept_text(blocks: list[Block]) -> int:
    return sum(b.chars for b in blocks if b.candidate)
