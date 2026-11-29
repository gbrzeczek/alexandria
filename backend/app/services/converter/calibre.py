"""Calibre ``ebook-convert`` for MOBI, AZW3, FB2, DOCX, RTF and TXT (SPEC §3.3 route 2)."""

import re
import shutil
from pathlib import Path

from app.services.job_base import JobCancelled, JobContext, JobError
from app.services.sanitizer import decode_text

from . import CALIBRE_FORMATS
from .process import run_process

_PERCENT = re.compile(r"^\s*(\d{1,3})%\s+(.*)$")
_TXT_ENCODINGS = {"cp1250": "cp1250", "iso-8859-2": "iso-8859-2", "cp1252": "cp1252"}


def calibre_command(binary: str, src: Path, dst: Path, fmt: str) -> list[str]:
    cmd = [binary, str(src), str(dst)]
    if fmt == "txt":
        # Calibre guesses legacy encodings poorly; Polish TXT files are often Windows-1250.
        _, enc = decode_text(src.read_bytes()[:2_000_000])
        cmd += ["--input-encoding", _TXT_ENCODINGS.get(enc, "utf-8")]
        cmd += ["--formatting-type", "auto", "--paragraph-type", "auto"]
    return cmd


def convert(
    ctx: JobContext,
    src: Path,
    fmt: str,
    *,
    binary: str,
    timeout: float,
) -> Path:
    """Convert ``src`` to ``<work_dir>/calibre.epub``. ``src`` is only read."""
    if fmt not in CALIBRE_FORMATS:
        raise JobError(f"Calibre does not handle .{fmt} files here")
    resolved = shutil.which(binary)
    if resolved is None:
        raise JobError(
            "Calibre (ebook-convert) is not installed on the server; it ships in the Docker image"
        )
    # Calibre picks the input plugin by extension; give it a private copy with the right one.
    staged = ctx.work_dir / f"input.{fmt}"
    shutil.copyfile(src, staged)
    out = ctx.work_dir / "calibre.epub"
    cmd = calibre_command(resolved, staged, out, fmt)
    if "--input-encoding" in cmd:
        ctx.log("calibre", f"text encoding: {cmd[cmd.index('--input-encoding') + 1]}")
    ctx.log("calibre", f"ebook-convert {fmt.upper()} → EPUB")

    def on_line(line: str) -> None:
        if m := _PERCENT.match(line):
            ctx.progress(0.05 + 0.8 * min(int(m.group(1)), 100) / 100, m.group(2).strip()[:120])

    result = run_process(
        cmd, cwd=ctx.work_dir, timeout=timeout, should_stop=lambda: ctx.stopping, on_line=on_line
    )
    if result.stopped:
        ctx.check()  # raises JobCancelled / JobInterrupted
        raise JobCancelled
    if result.timed_out:
        raise JobError(f"Calibre did not finish within {int(timeout // 60)} minutes")
    if result.returncode != 0 or not out.exists():
        last = [ln for ln in result.output_tail.splitlines() if ln.strip()][-6:]
        for line in last:
            ctx.log("calibre", line[:300])
        raise JobError(f"Calibre failed (exit code {result.returncode})")
    ctx.log("calibre", f"done in {result.seconds:.0f}s")
    return out
