import io
import zipfile
from pathlib import Path

import pymupdf
import pytest
from fastapi import FastAPI
from PIL import Image

from app.services.converter import calibre
from app.services.converter.epub_builder import markdown_to_chapters
from app.services.converter.pdf_structured import PdfPage, plan_requests
from app.services.converter.process import ProcessResult
from app.services.worker import Worker
from tests.conftest import API, Api
from tests.epubs import PANGRAM, make_epub, xhtml
from tests.fakes import FakeFactory


def job_of(api: Api) -> dict:
    (job,) = api.c.get(f"{API}/jobs").json()["items"][:1]
    return api.c.get(f"{API}/jobs/{job['id']}").json()


def epub_text(api: Api, book_id: int) -> str:
    r = api.c.get(f"{API}/books/{book_id}/files/epub")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return "\n".join(
            z.read(n).decode("utf-8") for n in z.namelist() if n.endswith((".xhtml", ".html"))
        )


# --- Calibre --------------------------------------------------------------------------------


@pytest.fixture
def fake_calibre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(cmd, *, cwd, timeout, should_stop, on_line, **kw):  # type: ignore[no-untyped-def]
        calls.append(list(cmd))
        on_line("50% Converting input to HTML...")
        make_epub(Path(cmd[2]), {"index.xhtml": xhtml(f"<p>{PANGRAM}</p>")})
        return ProcessResult(0, "done", False, False, 0.1)

    monkeypatch.setattr(calibre.shutil, "which", lambda b: f"/usr/bin/{b}")
    monkeypatch.setattr(calibre, "run_process", fake_run)
    return calls


@pytest.mark.parametrize("fmt", ["mobi", "azw3", "fb2", "docx", "rtf", "txt"])
def test_calibre_formats_route_through_ebook_convert_then_sanitizer(
    api: Api, worker: Worker, fake_calibre: list[list[str]], fmt: str
) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], f"Solaris.{fmt}", f"body {fmt} ".encode() * 20)
    worker.drain()
    job = job_of(api)
    assert job["status"] == "succeeded", job["error_message"]
    (cmd,) = fake_calibre
    assert "ebook-convert" in cmd[0]
    assert cmd[1].endswith(f"input.{fmt}") and cmd[2].endswith("calibre.epub")
    assert "Calibre" in job["log_text"] and "sanitized" in job["log_text"]
    text = epub_text(api, book_id)
    assert PANGRAM in text and text.startswith('<?xml version="1.0" encoding="utf-8"?>')


def test_cp1250_txt_gets_explicit_input_encoding(
    api: Api, worker: Worker, fake_calibre: list[list[str]]
) -> None:
    lib = api.library("Domowa")
    api.add_book(lib["id"], "notatki.txt", (PANGRAM * 5).encode("cp1250"))
    worker.drain()
    (cmd,) = fake_calibre
    assert cmd[cmd.index("--input-encoding") + 1] == "cp1250"
    assert "text encoding: cp1250" in job_of(api)["log_text"]


def test_calibre_missing_fails_with_clear_message(api: Api, worker: Worker) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "x.mobi", b"MOBI" * 30)
    worker.drain()
    job = job_of(api)
    assert (
        job["status"] == "failed"
        and "Calibre (ebook-convert) is not installed" in job["error_message"]
    )
    assert api.c.get(f"{API}/books/{book_id}").json()["conversion_status"] == "failed"


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (ProcessResult(None, "", True, False, 900), "did not finish within 15 minutes"),
        (ProcessResult(1, "Error: bad input", False, False, 1), "Calibre failed (exit code 1)"),
    ],
)
def test_calibre_timeout_and_errors(
    api: Api, worker: Worker, monkeypatch: pytest.MonkeyPatch, result: ProcessResult, message: str
) -> None:
    monkeypatch.setattr(calibre.shutil, "which", lambda b: "/usr/bin/ebook-convert")
    monkeypatch.setattr(calibre, "run_process", lambda *a, **k: result)
    lib = api.library("Domowa")
    api.add_book(lib["id"], "x.fb2", b"<FictionBook/>" * 10)
    worker.drain()
    assert message in job_of(api)["error_message"]


def test_real_process_runner_kills_on_timeout(tmp_path: Path) -> None:
    import sys

    from app.services.converter.process import run_process

    r = run_process([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path, timeout=1)
    assert r.timed_out and r.seconds < 5
    stop = run_process(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=tmp_path,
        timeout=30,
        should_stop=lambda: True,
    )
    assert stop.stopped and stop.seconds < 5


# --- PDF: AI structured ----------------------------------------------------------------------


def text_pdf(pages: int = 3) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 60), f"Running header  {i + 1}", fontsize=8)
        page.insert_text(
            (72, 100),
            f"Chapter {i + 1}\nThis is the body text of page {i + 1}, which goes on for a while\n"
            "and is broken across several lines with a hyphen-\nated word in it.\n"
            + "More sentences fill the page so it has a real text layer.\n"
            * 4,
            fontsize=11,
        )
    data = doc.tobytes()
    doc.close()
    return data


def scanned_pdf() -> bytes:
    img = Image.new("RGB", (400, 600), "white")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page()
        page.insert_image(page.rect, stream=buf.getvalue())
    data = doc.tobytes()
    doc.close()
    return data


def configure_ai(api: Api, *, text: bool = True, vision: bool = False) -> None:
    body: dict = {"ai": {}}
    if text:
        body["ai"]["text"] = {
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-chat",
            "api_key": "sk-text-secret-1234",
        }
    if vision:
        body["ai"]["vision"] = {
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.5-flash",
            "api_key": "sk-or-vision-secret-9876",
        }
    assert api.c.patch(f"{API}/settings", json=body).status_code == 200


CLEAN_MD = "# Rozdział pierwszy\n\nZażółć gęślą jaźń — *pchnąć* łódź.\n\n## Część\n\nDalszy ciąg."


def test_pdf_without_ai_fails_gracefully(api: Api, worker: Worker) -> None:
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Ferdydurke.pdf", text_pdf())
    worker.drain()
    job = job_of(api)
    assert job["status"] == "failed"
    assert "PDF conversion needs an AI model" in job["error_message"]
    assert "Settings" in job["error_message"]
    assert api.c.get(f"{API}/books/{book_id}").json()["conversion_status"] == "failed"


def test_text_pdf_goes_through_text_model(app: FastAPI, api: Api, worker: Worker) -> None:
    configure_ai(api)
    fake = FakeFactory({"text": lambda m: CLEAN_MD})
    app.state.convert_handler.llm_factory = fake
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Ferdydurke.pdf", text_pdf())
    worker.drain()
    job = job_of(api)
    assert job["status"] == "succeeded", job["error_message"]
    assert "text-based PDF, 3 pages" in job["log_text"]

    (profile,) = fake.profiles
    assert (
        profile.base_url == "https://api.deepseek.com" and profile.api_key == "sk-text-secret-1234"
    )
    (call,) = fake.clients["text"].calls  # three small pages fit one chunk
    system, user = call
    assert "hyphenated across line breaks" in system["content"]
    assert "Running header" in user["content"] and "page 1" in user["content"]

    text = epub_text(api, book_id)
    assert "Zażółć gęślą jaźń" in text and "<em>pchnąć</em>" in text
    assert "Rozdział pierwszy" in text
    assert "sk-text-secret" not in job["log_text"]


def test_scanned_pdf_needs_vision_model(app: FastAPI, api: Api, worker: Worker) -> None:
    configure_ai(api, text=True)
    app.state.convert_handler.llm_factory = FakeFactory({"text": lambda m: CLEAN_MD})
    lib = api.library("Domowa")
    api.add_book(lib["id"], "skan.pdf", scanned_pdf())
    worker.drain()
    assert "add a vision model in Settings" in job_of(api)["error_message"]


def test_scanned_pdf_pages_go_to_vision_model_in_batches(
    app: FastAPI, api: Api, worker: Worker
) -> None:
    configure_ai(api, text=False, vision=True)
    fake = FakeFactory({"vision": lambda m: "# Strona\n\nŁódź i źdźbło."})
    app.state.convert_handler.llm_factory = fake
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "skan.pdf", scanned_pdf())
    worker.drain()
    job = job_of(api)
    assert job["status"] == "succeeded", job["error_message"]
    (call,) = fake.clients["vision"].calls
    images = [p for p in call[1]["content"] if p["type"] == "image_url"]
    assert len(images) == 2 and images[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "Łódź i źdźbło" in epub_text(api, book_id)


def test_model_override_and_token_cap(app: FastAPI, api: Api, worker: Worker, settings) -> None:  # type: ignore[no-untyped-def]
    configure_ai(api)
    fake = FakeFactory({"text": lambda m: CLEAN_MD})
    app.state.convert_handler.llm_factory = fake
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "a.pdf", text_pdf())
    worker.drain()
    r = api.c.post(
        f"{API}/books/{book_id}/convert",
        json={"mode": "ai_structured", "model": "deepseek-reasoner"},
    )
    assert r.status_code == 202
    settings.ai_max_tokens_per_job = 50  # FakeLLM reports 100 tokens per call
    worker.drain()
    assert fake.profiles[-1].model == "deepseek-reasoner"
    job = job_of(api)
    assert job["status"] == "failed" and "tokens" in job["error_message"]
    # The previous EPUB stays when a reconversion fails.
    detail = api.c.get(f"{API}/books/{book_id}").json()
    assert detail["conversion_status"] == "ready" and detail["asset"]["epub_ready"]


def test_plan_requests_keeps_order_and_batches() -> None:
    pages = [
        PdfPage(1, "a" * 50, False),
        PdfPage(2, "b" * 50, False),
        PdfPage(3, "", True),
        PdfPage(4, "", True),
        PdfPage(5, "", True),
        PdfPage(6, "c" * 50, False),
    ]
    plan = plan_requests(pages, chunk_chars=80, batch_pages=2, text_available=True)
    assert [(r.kind, [p.number for p in r.pages]) for r in plan] == [
        ("text", [1]),
        ("text", [2]),
        ("vision", [3, 4]),
        ("vision", [5]),
        ("text", [6]),
    ]


def test_markdown_chapters() -> None:
    md = (
        "Wstęp bez nagłówka.\n\n# Jeden\n\nTekst *kursywa* i **pogrubienie**.\n\n"
        "* * *\n\n# Dwa\n\n- a\n- b"
    )
    chapters = markdown_to_chapters(md, fallback_title="Książka")
    assert [c.title for c in chapters] == ["Książka", "Jeden", "Dwa"]
    assert "<em>kursywa</em>" in chapters[1].body and '<hr class="scene"/>' in chapters[1].body
    assert "<ul><li>a</li><li>b</li></ul>" in chapters[2].body


# --- PDF: agentic rescue -------------------------------------------------------------------

GOOD_SCRIPT = """```python
import pymupdf
from ebooklib import epub
doc = pymupdf.open("input.pdf")
book = epub.EpubBook()
book.set_identifier("x"); book.set_title("T"); book.set_language("pl")
chapters = []
for i, page in enumerate(doc):
    c = epub.EpubHtml(title=f"Ch {i}", file_name=f"c{i}.xhtml", lang="pl")
    body = "".join(f"<p>{line}</p>" for line in page.get_text().splitlines())
    c.content = f"<html><body><h1>Ch {i}</h1>{body}</body></html>"
    book.add_item(c); chapters.append(c)
book.toc = chapters
book.add_item(epub.EpubNcx()); book.add_item(epub.EpubNav())
book.spine = chapters
epub.write_epub("output.epub", book)
print('RESULT {"chapters": %d, "chars": 0}' % len(chapters))
```"""

ESCAPING_SCRIPT = """```python
open("../../outside.txt", "w").write("gotcha")
```"""


def test_agentic_rescue_iterates_until_valid(
    app: FastAPI, api: Api, worker: Worker, settings, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    configure_ai(api)
    replies = iter([ESCAPING_SCRIPT, GOOD_SCRIPT])
    fake = FakeFactory({"text": lambda m: next(replies)})
    app.state.convert_handler.llm_factory = fake
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Atlas.pdf", text_pdf(4))
    app.state.convert_handler.llm_factory = FakeFactory({"text": lambda m: CLEAN_MD})
    worker.drain()  # Mode A on upload
    app.state.convert_handler.llm_factory = fake
    r = api.c.post(f"{API}/books/{book_id}/convert", json={"mode": "ai_agentic"})
    assert r.status_code == 202
    worker.drain()
    job = job_of(api)
    assert job["status"] == "succeeded", job["log_text"]
    calls = fake.clients["text"].calls
    assert len(calls) == 2
    # The second request carries the sandbox's refusal back to the model.
    assert "not allowed" in calls[1][-1]["content"]
    assert not (settings.tmp_dir / "outside.txt").exists()
    assert not list(settings.data_dir.rglob("outside.txt"))
    assert "accepted iteration 2" in job["log_text"]
    assert "body text of page 3" in epub_text(api, book_id)


def test_agentic_rescue_respects_iteration_cap(
    app: FastAPI, api: Api, worker: Worker, settings
) -> None:  # type: ignore[no-untyped-def]
    configure_ai(api)
    settings.agentic_max_iterations = 2
    fake = FakeFactory({"text": lambda m: "```python\nraise SystemExit(3)\n```"})
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "Atlas.pdf", text_pdf(4))
    app.state.convert_handler.llm_factory = FakeFactory({"text": lambda m: CLEAN_MD})
    worker.drain()
    app.state.convert_handler.llm_factory = fake
    api.c.post(f"{API}/books/{book_id}/convert", json={"mode": "ai_agentic"})
    worker.drain()
    job = job_of(api)
    assert job["status"] == "failed"
    assert "no good result in 2 iterations" in job["error_message"]
    assert len(fake.clients["text"].calls) == 2


def test_agentic_rescue_needs_text_layer(app: FastAPI, api: Api, worker: Worker) -> None:
    configure_ai(api, vision=True)
    app.state.convert_handler.llm_factory = FakeFactory(
        {"text": lambda m: GOOD_SCRIPT, "vision": lambda m: "# A\n\nb"}
    )
    lib = api.library("Domowa")
    book_id = api.add_book(lib["id"], "skan.pdf", scanned_pdf())
    worker.drain()
    api.c.post(f"{API}/books/{book_id}/convert", json={"mode": "ai_agentic"})
    worker.drain()
    assert "almost no text layer" in job_of(api)["error_message"]
