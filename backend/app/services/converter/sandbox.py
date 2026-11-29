"""Run generated Python in an isolated subprocess (AGENTS.md invariant 5).

* fresh temporary work directory per run; only the inputs are copied in;
* hard wall-clock timeout (process group killed), CPU/file-size/open-file limits;
* environment scrubbed (no secrets, no proxies), HOME/TMPDIR inside the work directory;
* ``sandbox_runner`` refuses writes outside the work directory, network and subprocesses.
"""

import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .process import run_process

RUNNER = Path(__file__).with_name("sandbox_runner.py")
MAX_FILE_BYTES = 512 * 1024 * 1024


@dataclass
class SandboxResult:
    returncode: int | None
    output: str
    timed_out: bool
    stopped: bool
    seconds: float
    work_dir: Path

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.stopped


def _limits(cpu_seconds: int) -> Callable[[], None]:
    def apply() -> None:
        import resource

        def setlimit(kind: int, value: int) -> None:
            try:
                _soft, hard = resource.getrlimit(kind)
                cap = value if hard == resource.RLIM_INFINITY else min(value, hard)
                resource.setrlimit(kind, (cap, cap))
            except (ValueError, OSError):
                pass  # not supported on this platform (e.g. RLIMIT_AS on macOS)

        setlimit(resource.RLIMIT_CPU, cpu_seconds)
        setlimit(resource.RLIMIT_FSIZE, MAX_FILE_BYTES)
        setlimit(resource.RLIMIT_NOFILE, 256)
        if sys.platform.startswith("linux"):
            setlimit(resource.RLIMIT_AS, 3 * 1024 * 1024 * 1024)

    return apply


def sandbox_env(work_dir: Path) -> dict[str, str]:
    tmp = work_dir / ".tmp"
    tmp.mkdir(exist_ok=True)
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(work_dir),
        "TMPDIR": str(tmp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "MPLBACKEND": "Agg",
    }


def run_script(
    code: str,
    work_dir: Path,
    *,
    inputs: dict[str, Path] | None = None,
    timeout: float,
    should_stop: Callable[[], bool] = lambda: False,
    on_line: Callable[[str], None] | None = None,
) -> SandboxResult:
    """Run ``code`` with ``work_dir`` (created fresh) as its only writable place."""
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True)
    for name, path in (inputs or {}).items():
        target = work_dir / name
        shutil.copyfile(path, target)
        target.chmod(0o444)
    (work_dir / "script.py").write_text(code, encoding="utf-8")
    preexec = _limits(int(timeout) + 5) if os.name == "posix" else None
    result = run_process(
        [sys.executable, "-I", "-X", "utf8", str(RUNNER), "script.py"],
        cwd=work_dir,
        env=sandbox_env(work_dir),
        timeout=timeout,
        should_stop=should_stop,
        on_line=on_line,
        preexec_fn=preexec,
        tail_lines=120,
    )
    return SandboxResult(
        returncode=result.returncode,
        output=result.output_tail,
        timed_out=result.timed_out,
        stopped=result.stopped,
        seconds=result.seconds,
        work_dir=work_dir,
    )
