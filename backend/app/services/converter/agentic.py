"""Mode B — agentic rescue for PDFs that Mode A mangles (SPEC §3.3).

The Text model inspects layout diagnostics and sample pages, writes a tailored extraction script,
and the script runs in :mod:`sandbox`. Each run's output is validated (sanitizer + text coverage
against the PDF's own text layer) and fed back to the model until the result is good, or until the
iteration cap, the token cap or the wall-clock limit is reached.
"""

import json
import re
import shutil
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.services.job_base import JobContext, JobError
from app.services.sanitizer import SanitizeError, sanitize_epub

from .llm import ChatClient, Message, TokenBudget
from .pdf_structured import open_pdf
from .sandbox import run_script

ACCEPT_RATIO = (0.85, 1.3)
FALLBACK_RATIO = 0.5
MIN_TEXT_LAYER = 500

SYSTEM = """You rescue books from difficult PDFs by writing Python extraction scripts.
Write ONE complete Python 3.12 script. It runs in a locked-down sandbox:
- The current directory holds input.pdf (read-only). Read nothing else.
- Write the finished book to ./output.epub. Only the current directory is writable.
- Available: pymupdf (import pymupdf), pdfplumber, bs4 (BeautifulSoup), ebooklib, PIL, lxml, \
and the standard library. No network, no subprocesses, no ctypes.
- Each run is killed after {timeout} seconds.
The EPUB must:
- split the book into chapters at its real chapter headings, with a table of contents;
- drop running headers, running footers and page numbers;
- join broken lines into paragraphs and repair words hyphenated across line breaks (Polish and \
English) while keeping real hyphens;
- keep every sentence of body text, with diacritics (ą ć ę ł ń ó ś ź ż) intact, as UTF-8 XHTML;
- set title "{title}", author "{author}" and language "{language}".
Print progress lines while working. As the very last line print:
RESULT {{"chapters": <int>, "chars": <int>}}
Reply with the script in a single ```python code block and nothing else."""

_CODE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)


@dataclass
class Candidate:
    path: Path
    ratio: float
    documents: int
    iteration: int

    @property
    def score(self) -> float:
        return -abs(1.0 - self.ratio) + min(self.documents, 30) * 0.002


def extract_code(reply: str) -> str | None:
    blocks = _CODE.findall(reply)
    if blocks:
        return max(blocks, key=len).strip()
    stripped = reply.strip()
    return stripped if stripped.startswith(("import ", "from ", "#")) else None


def pdf_text_chars(path: Path) -> int:
    with open_pdf(path) as doc:
        return sum(len("".join((p.get_text("text") or "").split())) for p in doc)


def diagnostics(path: Path) -> str:
    """Layout facts and sample text for the model's first attempt."""
    with open_pdf(path) as doc:
        n = len(doc)
        sizes: Counter[float] = Counter()
        fonts: Counter[str] = Counter()
        per_page: list[int] = []
        for page in doc:
            per_page.append(len((page.get_text("text") or "").strip()))
        sample_pages = sorted({0, 1, 2, n // 3, n // 2, max(0, n - 2)} & set(range(n)))
        for i in sample_pages:
            for block in doc[i].get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        sizes[round(span.get("size", 0), 1)] += len(span.get("text", ""))
                        fonts[span.get("font", "?")] += len(span.get("text", ""))
        samples = []
        for i in sample_pages[:5]:
            text = (doc[i].get_text("text") or "").strip()
            samples.append(f"--- page {i + 1} ---\n{text[:1500]}")
        toc = doc.get_toc(simple=True)[:40]
        w, h = doc[0].rect.width, doc[0].rect.height
    return "\n".join(
        [
            f"Pages: {n}; page size {w:.0f}×{h:.0f} pt",
            f"Characters per page (first 40): {per_page[:40]}",
            f"Font sizes by characters: {sizes.most_common(8)}",
            f"Fonts: {[f for f, _ in fonts.most_common(6)]}",
            f"Embedded TOC: {json.dumps(toc, ensure_ascii=False)}",
            "Sample pages:",
            *samples,
        ]
    )


def convert(
    ctx: JobContext,
    src: Path,
    *,
    llm: ChatClient | None,
    budget: TokenBudget,
    title: str,
    author: str | None,
    language: str,
    max_iterations: int,
    run_timeout: float,
    time_limit_seconds: float,
) -> Path:
    if llm is None:
        raise JobError("Agentic rescue needs a text model; add one in Settings, then reconvert")
    started = time.monotonic()
    target_chars = pdf_text_chars(src)
    if target_chars < MIN_TEXT_LAYER:
        raise JobError(
            "This PDF has almost no text layer; use “AI structured” with a vision model instead"
        )
    diag = diagnostics(src)
    ctx.log("inspect", f"text layer: {target_chars:,} characters")
    system = SYSTEM.format(
        timeout=int(run_timeout), title=title, author=author or "", language=language
    )
    base: list[Message] = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"PDF diagnostics:\n{diag}"},
    ]
    history: list[Message] = []
    best: Candidate | None = None
    limit_min = max(1, round(time_limit_seconds / 60))
    iteration = 0

    for iteration in range(1, max_iterations + 1):
        ctx.check()
        remaining = time_limit_seconds - (time.monotonic() - started)
        if remaining < 15:
            ctx.log("agent", f"time limit reached before iteration {iteration}")
            break
        ctx.progress(
            0.05 + 0.9 * (iteration - 1) / max_iterations,
            f"Iteration {iteration} of {max_iterations}",
        )
        reply = llm.complete(base + history, max_tokens=8000, temperature=0.2)
        budget.add(reply, estimate_from=diag)
        code = extract_code(reply.text)
        if code is None:
            ctx.log("agent", f"iteration {iteration}: the model sent no script")
            history = [
                {"role": "assistant", "content": reply.text[:2000]},
                {"role": "user", "content": "Reply with the complete script in a ```python block."},
            ]
            continue
        ctx.log("agent", f"iteration {iteration}: running a {len(code.splitlines())}-line script")
        run_dir = ctx.work_dir / f"run-{iteration}"
        step = 0.05 + 0.9 * (iteration - 0.5) / max_iterations

        def on_line(line: str, step: float = step) -> None:
            if line.strip() and not line.startswith(("RESULT", "Traceback", " ")):
                ctx.progress(step, line.strip()[:120])

        result = run_script(
            code,
            run_dir,
            inputs={"input.pdf": src},
            timeout=min(run_timeout, remaining),
            should_stop=lambda: ctx.stopping,
            on_line=on_line,
        )
        if result.stopped:
            ctx.check()
        output = run_dir / "output.epub"
        if result.timed_out:
            feedback = (
                f"The script was killed after {result.seconds:.0f}s (time limit). Make it faster."
            )
            ctx.log("sandbox", f"iteration {iteration}: timed out")
        elif not result.ok or not output.exists():
            tail = result.output[-3000:]
            feedback = (
                f"The script failed (exit code {result.returncode}) or wrote no output.epub. "
                f"Last output:\n{tail}"
            )
            last = [ln for ln in result.output.splitlines() if ln.strip()][-1:] or ["no output"]
            ctx.log("sandbox", f"iteration {iteration}: failed: {last[0][:200]}")
        else:
            checked = ctx.work_dir / f"candidate-{iteration}.epub"
            try:
                report = sanitize_epub(output, checked)
            except SanitizeError as exc:
                feedback = f"output.epub is not a valid EPUB: {exc}. Fix the packaging."
                ctx.log("validate", f"iteration {iteration}: {exc}")
            else:
                ratio = report.text_chars / target_chars
                cand = Candidate(checked, ratio, report.documents, iteration)
                ctx.log(
                    "validate",
                    f"iteration {iteration}: {report.documents} documents, "
                    f"{ratio:.0%} of the PDF's text",
                )
                if best is None or cand.score > best.score:
                    best = cand
                if ACCEPT_RATIO[0] <= ratio <= ACCEPT_RATIO[1] and report.documents >= 1:
                    ctx.log("agent", f"accepted iteration {iteration}")
                    return _keep(ctx, cand)
                if ratio < ACCEPT_RATIO[0]:
                    feedback = (
                        f"The EPUB holds only {ratio:.0%} of the PDF's text "
                        f"({report.text_chars:,} of {target_chars:,} non-space characters). "
                        "Text is being lost; fix the extraction."
                    )
                else:
                    feedback = (
                        f"The EPUB holds {ratio:.0%} of the PDF's text: content is duplicated "
                        "(repeated pages or headers kept?). Fix it."
                    )
                if report.documents < 2:
                    feedback += " Also split the book into chapters."
        history = [
            {"role": "assistant", "content": f"```python\n{code}\n```"},
            {"role": "user", "content": f"{feedback}\nSend the corrected complete script."},
        ]
        shutil.rmtree(run_dir, ignore_errors=True)

    if best is not None and best.ratio >= FALLBACK_RATIO:
        ctx.log("agent", f"using the best attempt (iteration {best.iteration}, {best.ratio:.0%})")
        return _keep(ctx, best)
    out_of_time = time.monotonic() - started >= time_limit_seconds - 15
    if out_of_time:
        raise JobError(
            f"Agentic rescue hit its {limit_min}-minute limit after {iteration} of "
            f"{max_iterations} iterations"
        )
    raise JobError(f"Agentic rescue found no good result in {max_iterations} iterations")


def _keep(ctx: JobContext, cand: Candidate) -> Path:
    final = ctx.work_dir / "agentic.epub"
    shutil.copyfile(cand.path, final)
    return final
