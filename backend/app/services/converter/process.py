"""Run a child process with a hard timeout, live output and prompt cancellation."""

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ProcessResult:
    returncode: int | None
    output_tail: str
    timed_out: bool
    stopped: bool
    seconds: float


def _kill_group(proc: subprocess.Popen[str]) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:  # pragma: no cover
            proc.kill()
    except ProcessLookupError:
        pass


def run_process(
    cmd: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    env: dict[str, str] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    on_line: Callable[[str], None] | None = None,
    preexec_fn: Callable[[], None] | None = None,
    tail_lines: int = 60,
) -> ProcessResult:
    """Run ``cmd``; kill its whole process group on timeout or when ``should_stop()``."""
    start = time.monotonic()
    proc = subprocess.Popen(
        list(cmd),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
        preexec_fn=preexec_fn,
    )
    tail: deque[str] = deque(maxlen=tail_lines)

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            tail.append(line)
            if on_line is not None:
                with contextlib.suppress(Exception):  # a logging hiccup must not kill the pump
                    on_line(line)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    timed_out = stopped = False
    while True:
        try:
            proc.wait(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() - start > timeout:
            timed_out = True
        elif should_stop():
            stopped = True
        if timed_out or stopped:
            _kill_group(proc)
            proc.wait()
            break
    if os.name == "posix":  # children the script left behind
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    reader.join(timeout=2)
    return ProcessResult(
        returncode=proc.returncode,
        output_tail="\n".join(tail),
        timed_out=timed_out,
        stopped=stopped,
        seconds=time.monotonic() - start,
    )
