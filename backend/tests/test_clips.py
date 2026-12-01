"""Web clips (SPEC §3.11): a web page into the library as a reader-mode EPUB."""

import io
import json
import random
import zipfile
from pathlib import Path
from typing import Any

import httpx
import lxml.html
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app.models import Job
from app.services.clips import assemble, blocks, epub, images, page
from app.services.clips.urls import check_url, normalize_url
from app.services.sanitizer import verify_epub
from tests.conftest import API, Api, use_transport
from tests.test_discover import Site

FIXTURES = Path(__file__).parent / "fixtures" / "clips"
BLOG = "https://blog.example.com/posts/wal"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def html(body: bytes, content_type: str = "text/html; charset=utf-8") -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": content_type})


def png(size: tuple[int, int], *, noisy: bool = False, alpha: bool = False) -> bytes:
    img = Image.new("RGBA" if alpha else "RGB", size, (91, 35, 51))
    if noisy:  # a "photo": far more than 256 colours
        rnd = random.Random(1)
        img.putdata(
            [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))] * 0
            or [
                (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
                for _ in range(size[0] * size[1])
            ]
        )
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def image(body: bytes, kind: str = "image/png") -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": kind})


def blog_site(**extra: Any) -> Site:
    return Site(
        {
            BLOG: html(fixture("blog.html")),
            "https://blog.example.com/media/wal-cover.png": image(png((1200, 630))),
            "https://blog.example.com/media/wal-layout.png": image(png((1200, 800), noisy=True)),
            **extra,
        }
    )


def clip(client: TestClient, url: str, library_id: int, **body: Any) -> httpx.Response:
    return client.post(f"{API}/clips", json={"url": url, "library_id": library_id, **body})


def run(app: FastAPI) -> None:
    """Run the queued clips (fetch lane); conversions they queue stay in the main lane."""
    app.state.fetch_worker.drain()


def job_of(client: TestClient, res: httpx.Response) -> dict[str, Any]:
    return client.get(f"{API}/jobs/{res.json()['job']['id']}").json()


def epub_of(client: TestClient, book_id: int) -> zipfile.ZipFile:
    r = client.get(f"{API}/books/{book_id}/files/original")
    assert r.status_code == 200
    return zipfile.ZipFile(io.BytesIO(r.content))


def assert_references_resolve(zf: zipfile.ZipFile) -> None:
    """Every stylesheet, image and page a document points at is in the EPUB."""
    import posixpath
    import re

    names = set(zf.namelist())
    pages = [n for n in names if n.endswith(".xhtml")]
    for name in pages:
        doc = zf.read(name).decode("utf-8")
        refs = re.findall(r'(?:href|src)="([^"#:]+)(?:#[^"]*)?"', doc)
        assert any(r.endswith(".css") for r in refs) or name.endswith("nav.xhtml"), name
        for ref in refs:
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), ref))
            assert target in names, (name, ref)


def part(zf: zipfile.ZipFile, name: str) -> str:
    match = [n for n in zf.namelist() if n.endswith(name)]
    assert match, zf.namelist()
    return zf.read(match[0]).decode("utf-8")


# --- End to end ----------------------------------------------------------------------------


def test_clip_adds_the_article_as_an_epub(
    app: FastAPI, client: TestClient, api: Api, tmp_path: Path
) -> None:
    site = blog_site(**{BLOG + "?utm_source=rss": html(fixture("blog.html"))})
    use_transport(app, httpx.MockTransport(site))
    lib = api.library("Reading")
    folder = api.folder(lib["id"], "Articles")

    r = clip(client, BLOG + "?utm_source=rss#comments", lib["id"], folder_id=folder["id"])
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "queued"
    assert r.json()["job"]["type"] == "clip"
    run(app)

    job = job_of(client, r)
    assert job["status"] == "succeeded", job["log_text"]
    result = job["result"]
    assert result["status"] == "added" and result["selected_by"] == "readability"
    assert result["images_kept"] == 1 and result["images_failed"] == 0
    assert job["title"] == "How SQLite's WAL works"

    book = client.get(f"{API}/books/{result['book_id']}").json()
    assert book["title"] == "How SQLite's WAL works"
    assert book["author"] == "Jane Doe, John Roe"
    assert book["publisher"] == "Example Blog"
    assert book["published_year"] == 2024
    assert book["language"] == "en"
    assert book["metadata_sources"]["title"] == "provider:web"
    assert book["folder_path"][-1]["id"] == folder["id"]
    assert book["source"] == {
        "ref": "web:https://blog.example.com/posts/wal",
        "label": "blog.example.com",
        "url": "https://blog.example.com/posts/wal",
    }
    assert book["asset"]["original_format"] == "epub"
    assert book["asset"]["original_filename"] == "Example Blog - How SQLite's WAL works.epub"
    assert book["asset"]["cover_source"] == "provider:web"  # the lead image

    zf = epub_of(client, book["id"])
    text = part(zf, "part-001.xhtml")
    # Code keeps every character and space, without highlighting markup or the copy button.
    assert "pWal-&gt;readLock &lt; 0 &amp;&amp; x" in text
    assert "// keep the    spacing" in text
    assert '<p class="code-lang">c</p>' in text
    assert "<span" not in text and "Copy" not in text
    # The line-numbered code table became one code block without the numbers.
    assert "PRAGMA wal_checkpoint(TRUNCATE);\nPRAGMA journal_mode;</pre>" in text
    # Widgets and navigation are gone; the title is on the title page, not repeated.
    for junk in ("cookies", "Share on", "Subscribe", "Related posts", "Archive", "© 2024"):
        assert junk not in text, junk
    assert "<h2>How SQLite" not in text
    # The footnote is kept and linked both ways.
    assert 'href="#fn1"' in text and 'id="fn1"' in text and 'href="#fnref1"' in text
    # The lazy-loaded figure points at its converted file; the tracking pixel was never fetched.
    images_in = [n for n in zf.namelist() if "/images/" in n or n.startswith("images/")]
    assert len(images_in) == 1 and images_in[0].endswith(".jpg")
    assert 'src="images/img-' in text and 'alt="WAL file layout"' in text
    assert_references_resolve(zf)
    assert "https://blog.example.com/pixel.gif" not in site.urls()
    layout = next(r for r in site.seen if r.url.path == "/media/wal-layout.png")
    assert layout.headers["referer"] == BLOG + "?utm_source=rss"
    assert layout.headers["user-agent"].startswith("Alexandria/")

    title_page = part(zf, "title.xhtml")
    assert "Jane Doe, John Roe" in title_page and "Example Blog · 2 May 2024" in title_page
    assert "https://blog.example.com/posts/wal?utm_source=rss" in title_page
    assert "Clipped on" in title_page
    links = part(zf, "links.xhtml")
    assert "https://www.sqlite.org/wal.html" in links and "official documentation" in links

    original = tmp_path / "clip.epub"
    original.write_bytes(client.get(f"{API}/books/{book['id']}/files/original").content)
    assert verify_epub(original) == []

    queued = {j.type for j in _jobs(app, "queued")}
    assert queued == {"convert"}  # in the main lane; tests run without metadata jobs on upload
    assert app.state.worker.drain() == 1


def test_repeat_clips_are_recognised(app: FastAPI, client: TestClient, api: Api) -> None:
    use_transport(app, httpx.MockTransport(blog_site()))
    lib = api.library("Reading")
    first = clip(client, BLOG, lib["id"])
    assert first.status_code == 202

    # Still on its way: the same job comes back.
    busy = clip(client, BLOG + "?fbclid=abc", lib["id"])
    assert busy.status_code == 200
    assert busy.json()["status"] == "in_progress"
    assert busy.json()["job"]["id"] == first.json()["job"]["id"]

    run(app)
    book_id = job_of(client, first)["result"]["book_id"]
    again = clip(client, "HTTPS://Blog.Example.com/posts/wal#top", lib["id"])
    assert again.status_code == 200
    assert again.json() == {
        "status": "exists",
        "book_id": book_id,
        "job": None,
        "library_id": lib["id"],
        "folder_id": None,
    }

    # Another library is separate, and "again" clips anyway (a new book).
    other = api.library("Other")
    assert clip(client, BLOG, other["id"]).json()["status"] == "queued"
    forced = clip(client, BLOG, lib["id"], again=True)
    assert forced.status_code == 202
    run(app)
    assert job_of(client, forced)["result"]["status"] == "added"
    assert job_of(client, forced)["result"]["book_id"] != book_id


def test_a_canonical_address_already_clipped_is_skipped_in_the_job(
    app: FastAPI, client: TestClient, api: Api
) -> None:
    alias = "https://blog.example.com/p/123"
    use_transport(app, httpx.MockTransport(blog_site(**{alias: html(fixture("blog.html"))})))
    lib = api.library("Reading")
    first = clip(client, BLOG, lib["id"])
    run(app)
    second = clip(client, alias, lib["id"])
    assert second.status_code == 202  # the request can't know the page's canonical address
    run(app)
    job = job_of(client, second)
    assert job["status"] == "succeeded"
    assert job["result"]["status"] == "skipped"
    assert job["result"]["existing_book_id"] == job_of(client, first)["result"]["book_id"]


def test_polish_page_in_windows_1250(app: FastAPI, client: TestClient, api: Api) -> None:
    url = "https://gazeta.example.pl/lodz"
    site = Site(
        {
            url: html(fixture("news-pl.html"), "text/html"),
            "https://gazeta.example.pl/zdjecia/lodz.jpg": image(png((500, 375)), "image/jpeg"),
        }
    )
    use_transport(app, httpx.MockTransport(site))
    lib = api.library("Prasa")
    r = clip(client, url, lib["id"])
    run(app)
    job = job_of(client, r)
    assert job["status"] == "succeeded", job["log_text"]
    book = client.get(f"{API}/books/{job['result']['book_id']}").json()
    assert book["title"] == "Żółta łódź wróciła do portu"
    assert book["author"] == "Łukasz Żurawski"
    assert book["language"] == "pl"
    assert book["publisher"] == "Gazeta Przykładowa"
    assert book["asset"]["cover_source"] == "generated"  # no lead image, and 500 px is narrow

    text = part(epub_of(client, book["id"]), "part-001.xhtml")
    assert (
        "„Fale miały po cztery metry, a wiatr zrywał siatki” – opowiada kapitan Grzegorz Ślęzak"
        in text
    )
    assert 'alt="Żółta łódź w porcie w Łebie"' in text  # the <noscript> image, not the placeholder
    for junk in ("Reklama", "Udostępnij", "Komentarze", "Strona główna"):
        assert junk not in text, junk
    assert text.startswith('<?xml version="1.0" encoding="utf-8"?>')


def test_wikipedia_style_page(app: FastAPI, client: TestClient, api: Api) -> None:
    url = "https://en.wikipedia.org/wiki/Euler%27s_identity"
    use_transport(app, httpx.MockTransport(Site({url: html(fixture("wiki.html"))})))
    lib = api.library("Maths")
    r = clip(client, url, lib["id"])
    run(app)
    job = job_of(client, r)
    assert job["status"] == "succeeded", job["log_text"]
    zf = epub_of(client, job["result"]["book_id"])
    text = part(zf, "part-001.xhtml")
    assert '<code class="tex">e^{i\\pi} + 1 = 0</code>' in text
    assert '<pre class="tex">e^{ix} = \\cos x + i\\sin x</pre>' in text
    assert 'href="#cite_note-1"' in text and 'id="cite_note-1"' in text
    assert "[edit]" not in text and "Random article" not in text and "Privacy policy" not in text
    assert "/wiki/A" not in text  # the navbox
    assert "Leonhard Euler" in text  # the infobox is part of the article
    assert "Euler: The Master of Us All" in part(zf, "links.xhtml")


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(403, text="no"), "The site refused the download (403)"),
        (httpx.Response(404, text="gone"), "Page not found (404)."),
        (
            httpx.Response(
                200, content=b"%PDF-1.7 ...", headers={"content-type": "application/pdf"}
            ),
            "This link is a PDF, not a web page",
        ),
        (html(fixture("nav-only.html")), "Couldn't find an article on this page"),
        (html(fixture("js-shell.html")), "Couldn't find an article on this page"),
        (httpx.Response(503, text="busy"), "answered with an error (HTTP 503)"),
    ],
)
def test_failures_explain_themselves(
    app: FastAPI, client: TestClient, api: Api, response: httpx.Response, message: str
) -> None:
    url = "https://example.com/page"
    use_transport(app, httpx.MockTransport(Site({url: response})))
    lib = api.library("Reading")
    r = clip(client, url, lib["id"])
    run(app)
    job = job_of(client, r)
    assert job["status"] == "failed"
    assert message in job["error_message"]
    assert api.books(lib["id"]) == []


def test_unreachable_site(app: FastAPI, client: TestClient, api: Api) -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    use_transport(app, httpx.MockTransport(timeout))
    lib = api.library("Reading")
    r = clip(client, "https://slow.example.com/a", lib["id"])
    run(app)
    assert "Couldn't reach slow.example.com" in job_of(client, r)["error_message"]


def test_a_failed_image_becomes_its_alt_text(app: FastAPI, client: TestClient, api: Api) -> None:
    site = blog_site()
    del site.routes["https://blog.example.com/media/wal-layout.png"]
    use_transport(app, httpx.MockTransport(site))
    lib = api.library("Reading")
    r = clip(client, BLOG, lib["id"])
    run(app)
    job = job_of(client, r)
    assert job["status"] == "succeeded"
    assert job["result"]["images_failed"] == 1
    text = part(epub_of(client, job["result"]["book_id"]), "part-001.xhtml")
    assert '<em class="img-missing">[Image: WAL file layout]</em>' in text
    assert "Figure 1: frames and the wal-index." in text


def test_request_validation(client: TestClient, api: Api) -> None:
    lib = api.library("Reading")
    other = api.library("Other")
    folder = api.folder(other["id"], "Elsewhere")
    for url in ("", "ftp://example.com/a", "https://", "https://user:pw@example.com/a", "notaurl"):
        r = clip(client, url, lib["id"])
        assert r.status_code == 422, (url, r.text)
    assert clip(client, BLOG, 9999).status_code == 404
    assert clip(client, BLOG, lib["id"], folder_id=folder["id"]).status_code == 422


# --- Units ---------------------------------------------------------------------------------


def test_normalize_url() -> None:
    assert (
        normalize_url("HTTPS://WWW.Example.com:443/a/b?utm_source=x&id=3&fbclid=y#frag")
        == "https://www.example.com/a/b?id=3"
    )
    assert normalize_url("http://example.com") == "http://example.com/"
    assert normalize_url("http://example.com:8080/x") == "http://example.com:8080/x"
    assert check_url("  https://example.com/a  ") == "https://example.com/a"
    with pytest.raises(ValueError, match="too long"):
        check_url("https://example.com/" + "a" * 3000)


def test_best_image_url() -> None:
    def best(markup: str) -> str | None:
        el = lxml.html.fragment_fromstring(markup, create_parent="div")
        return images.best_url(next(el.iter("img")), "https://site.example/post/")

    assert best('<img src="a.png">') == "https://site.example/post/a.png"
    assert best('<img srcset="s.png 400w, l.png 1600w, m.png 800w">') == (
        "https://site.example/post/l.png"
    )
    assert best('<img srcset="a.png, b.png 2x">') == "https://site.example/post/b.png"
    assert best('<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" data-src="/real.jpg">') == (
        "https://site.example/real.jpg"
    )
    assert best('<picture><source srcset="/x.avif 2x"><img src="/x.jpg"></picture>') == (
        "https://site.example/x.avif"
    )
    assert best(
        '<picture><source type="image/jxl" srcset="/x.jxl"><img src="/x.jpg"></picture>'
    ) == ("https://site.example/x.jpg")
    assert best('<img src="javascript:alert(1)">') is None


def test_image_conversion() -> None:
    photo = images.convert(png((2400, 1200), noisy=True), "a")
    assert photo is not None and photo.media_type == "image/jpeg"
    assert (photo.width, photo.height) == (1600, 800)
    diagram = images.convert(png((300, 200), alpha=True), "b")
    assert diagram is not None and diagram.media_type == "image/png"
    flat = images.convert(png((300, 200)), "c")
    assert flat is not None and flat.media_type == "image/png"  # few colours: a screenshot
    webp = io.BytesIO()
    Image.new("RGB", (300, 200), (1, 2, 3)).save(webp, "WEBP")
    assert images.convert(webp.getvalue(), "d").name.endswith(".png")  # type: ignore[union-attr]
    assert images.convert(png((1, 1)), "e") is None
    with pytest.raises(images.ImageError):
        images.convert(b"<svg/>", "f")


def test_title_cleanup_and_metadata_fallbacks() -> None:
    doc = page.parse(
        "<html lang='pl-PL'><head><title>Zażółć gęślą jaźń – Mój Blog</title>"
        "<meta property='og:site_name' content='Mój Blog'>"
        "<meta name='author' content='https://twitter.com/someone'>"
        "</head><body><time datetime='2021-03-04'>4 marca</time></body></html>"
    )
    meta = page.read_meta(doc, "https://blog.example.pl/x")
    assert meta.title == "Zażółć gęślą jaźń"
    assert meta.authors == []  # a profile URL is not a name
    assert meta.language == "pl" and meta.published == "2021-03-04"


def test_long_articles_are_split_at_h2_with_links_kept(tmp_path: Path) -> None:
    sections = "".join(
        f"<h2>Part {i}</h2>" + f"<p>{'Lorem ipsum dolor sit amet. ' * 900}</p>" for i in range(3)
    )
    body = (
        f"<div><p>Intro with a note<a href='#n1'>1</a>.</p>{sections}"
        "<ol><li id='n1'>The note.</li></ol></div>"
    )
    root = lxml.html.fragment_fromstring(body)
    found = blocks.segment(root)
    for b in found:
        b.candidate = True
    art = assemble.build(found, base="https://x.example/", page_url="https://x.example/", title="T")
    info = epub.ClipInfo(
        title="T",
        authors=[],
        site=None,
        published=None,
        language="en",
        description=None,
        url="https://x.example/",
        clipped_on=__import__("datetime").date(2026, 11, 30),
    )
    path = epub.build(tmp_path / "long.epub", art, info)
    with zipfile.ZipFile(path) as zf:
        names = sorted(n for n in zf.namelist() if "part-" in n)
        assert len(names) == 4  # the intro, then one part per <h2>
        first = zf.read(names[0]).decode()
        assert 'href="part-004.xhtml#n1"' in first


def _jobs(app: FastAPI, status: str) -> list[Job]:
    with app.state.db.sessionmaker() as s:
        return list(s.scalars(select(Job).where(Job.status == status)))


def test_clip_jobs_are_listed_with_their_page_title(
    app: FastAPI, client: TestClient, api: Api
) -> None:
    use_transport(app, httpx.MockTransport(blog_site()))
    lib = api.library("Reading")
    r = clip(client, BLOG, lib["id"])
    listed = client.get(f"{API}/jobs").json()["items"][0]
    assert listed["type"] == "clip" and listed["title"] == BLOG  # before the page is read
    run(app)
    items = client.get(f"{API}/jobs").json()["items"]
    listed = next(j for j in items if j["id"] == r.json()["job"]["id"])
    assert listed["title"] == "How SQLite's WAL works"
    payload = json.loads(_jobs(app, "succeeded")[0].payload_json)
    assert payload["site"] == "Example Blog"


def test_divs_styled_as_code_become_code_blocks() -> None:
    """Terminal transcripts made of <div>s (Tailwind ``font-mono whitespace-pre-wrap``)."""
    doc = page.parse(
        "<html><body><article><p>Run it, then talk to it like this, for a while:</p>"
        '<div class="terminal-chat font-mono p-4 whitespace-pre-wrap">'
        '<div class="m-0">$ go run main.go</div> <div>  indented: <span>You</span>: hi</div>'
        "</div>"
        '<div style="font-family: Menlo, monospace">plain   spacing kept</div>'
        '<div class="font-mono"><pre>already code</pre></div>'
        "</article></body></html>"
    )
    body = page.clean(doc, "https://x.example/")
    pres = [p.text for p in body.iter("pre")]
    assert pres == ["$ go run main.go\n  indented: You: hi", "plain   spacing kept", "already code"]


def test_content_hidden_for_animations_is_kept_and_hidden_elements_are_not() -> None:
    doc = page.parse(
        "<html><body><article>"
        '<div style="visibility:hidden"><p>Revealed on scroll, still part of the article.</p></div>'
        '<div style="display: none"><p>A collapsed accordion panel.</p></div>'
        "<p hidden>A hidden template.</p>"
        "</article></body></html>"
    )
    text = page.clean(doc, "https://x.example/").text_content()
    assert "Revealed on scroll" in text and "collapsed accordion" in text
    assert "hidden template" not in text


def test_back_matter_after_the_article_is_kept() -> None:
    para = "<p>{}: a paragraph with enough words, commas, and length to count as article text.</p>"
    doc = page.parse(
        "<html><body><main><article>" + "".join(para.format(i) for i in range(6)) + "</article>"
        '<section class="theme-slate"><h2>Authors &amp; acknowledgements</h2>'
        "<h3>Acknowledgements</h3><p>Written by the team, with thanks to everyone.</p>"
        "<h3>Our mission</h3><p>We are a company that does things.</p></section></main>"
        "<footer><h3>References</h3><ul><li><a href='/a'>Privacy</a></li></ul></footer>"
        "</body></html>"
    )
    body = page.clean(doc, "https://x.example/")
    found = blocks.segment(body)
    blocks.mark_candidate(body, found)
    kept = " | ".join(b.text for b in found if b.candidate)
    assert "Authors & acknowledgements" in kept and "Written by the team" in kept
    assert "Our mission" not in kept and "company that does things" not in kept
    assert "Privacy" not in kept  # a footer heading never counts


def test_clip_css_is_kindle_kfx_safe() -> None:
    """Keep <pre> at 1em and omit body/p line-height so KFX doesn't rescale prose or spacing."""
    import re

    rules = {sel.strip(): body for sel, body in re.findall(r"([^{}]+)\{([^{}]+)\}", epub.CSS)}
    assert "line-height" not in rules["body"]
    assert "line-height" not in rules["p"]
    assert not any(
        "line-height" in body and re.search(r"(^|,)\s*(body|p)\s*(,|$)", sel)
        for sel, body in rules.items()
    )
    assert re.search(r"font-size\s*:\s*1em\b", rules["pre"])


def test_inline_link_icons_and_favicons_are_dropped_while_content_images_stay() -> None:
    doc = page.parse(
        "<html><body><article>"
        # Manus-style favicon inside a text-bearing link with a 1em span wrapper.
        '<p>Due to the <a href="https://en.wikipedia.org/wiki/Autoregressive_model">'
        '<span class="relative me-1 inline-block size-[1em] align-[-2px]">'
        '<img src="https://api.manus.im/api/website_tool/fetch_website_favicon?host=en.wikipedia.org"'
        ' alt="" class="size-full"/></span>autoregressive</a> nature, and '
        # Generic non-favicon icon inside a text-bearing link.
        '<a href="https://docs.example.com"><img src="/assets/badge.png" alt=""/>docs</a>.</p>'
        # Favicon / emoji / small CSS- or HTML-sized icons sitting outside <a>.
        '<p><img src="https://www.google.com/s2/favicons?domain=example.com&amp;sz=128" alt=""/> '
        '<img src="/favicon-32x32.png" alt=""/> '
        '<img src="/smile.png" class="wp-smiley" alt=":)"/> '
        '<img src="/retina-icon.png" width="16" height="16" alt=""/> '
        '<img src="/css-icon.png" style="width: 1em; height: 1em" alt=""/> '
        '<span class="inline-block w-4 h-4"><img src="/tw-icon.png" alt=""/></span> '
        "Keep this sentence intact.</p>"
        # Lightbox link (only an sr-only label besides the image) must survive.
        '<p><a href="/full.png"><img src="/diagram.png" alt="Architecture"/>'
        '<span class="sr-only">Open full size</span></a></p>'
        # Linked <figure> survives, while an inline link icon inside <figcaption> is dropped.
        '<figure><a href="/fig.png"><img src="/fig-thumb.png" alt="Fig"/>'
        'Click to enlarge</a><figcaption>Source: <a href="https://example.org">'
        '<img src="/assets/cap-icon.png" alt=""/>Example</a></figcaption></figure>'
        '<p><a href="/big.png"><img src="/big-thumb.png" width="600" height="400" alt="Big"/>'
        "Enlarge</a></p>"
        # Real images whose path mentions "favicons", wide thin diagrams, and responsive Tailwind.
        '<p><img src="/posts/favicons/architecture.png" alt="How favicons work"/></p>'
        '<p><img src="/banner.png" width="600" height="30" alt="Timeline"/></p>'
        '<p><img src="/resp.png" class="size-4 md:size-64" alt="Responsive"/></p>'
        "</article></body></html>"
    )
    body = page.clean(doc, "https://site.example/post")
    found = blocks.segment(body)
    for b in found:
        b.candidate = True
    art = assemble.build(
        found, base="https://site.example/post", page_url="https://site.example/post", title=None
    )

    assert art.image_urls == [
        "https://site.example/diagram.png",
        "https://site.example/fig-thumb.png",
        "https://site.example/big-thumb.png",
        "https://site.example/posts/favicons/architecture.png",
        "https://site.example/banner.png",
        "https://site.example/resp.png",
    ]
    xhtml = assemble.to_xhtml(art.root)
    assert (
        '<a href="https://en.wikipedia.org/wiki/Autoregressive_model">autoregressive</a>' in xhtml
    )
    assert '<a href="https://docs.example.com">docs</a>' in xhtml
    assert "Keep this sentence intact." in xhtml
