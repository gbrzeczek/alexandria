import os
import sys
from pathlib import Path

import pytest

from app.services.converter.agentic import extract_code
from app.services.converter.sandbox import run_script


def test_sandbox_runs_code_in_its_own_directory(tmp_path: Path) -> None:
    src = tmp_path / "input.pdf"
    src.write_bytes(b"%PDF-1.4 fake")
    r = run_script(
        "import os\nprint(open('input.pdf','rb').read()[:4])\nopen('out.txt','w').write('ok')\n"
        "print(os.getcwd())",
        tmp_path / "box",
        inputs={"input.pdf": src},
        timeout=30,
    )
    assert r.ok, r.output
    assert "b'%PDF'" in r.output
    assert (tmp_path / "box" / "out.txt").read_text() == "ok"


@pytest.mark.parametrize(
    "attack",
    [
        "open('../escaped.txt', 'w').write('x')",
        "open(os.path.expanduser('~/../escaped.txt'), 'a')",
        "import pathlib; pathlib.Path('../escaped.txt').write_text('x')",
        "os.rename('script.py', '../escaped.txt')",
        "import shutil; shutil.copyfile('script.py', '../escaped.txt')",
        "os.symlink('../escaped.txt', 'link'); open('link', 'w').write('x')",
        "import pymupdf; d = pymupdf.open(); d.new_page(); d.save('../escaped.txt')",
        "fd = os.open('../escaped.txt', os.O_WRONLY | os.O_CREAT); os.write(fd, b'x')",
    ],
)
def test_writes_outside_the_work_directory_are_blocked(tmp_path: Path, attack: str) -> None:
    r = run_script(f"import os\n{attack}\n", tmp_path / "box", timeout=30)
    assert not r.ok
    assert "PermissionError" in r.output and "not allowed" in r.output
    assert not (tmp_path / "escaped.txt").exists()


@pytest.mark.parametrize(
    "attack",
    [
        "import subprocess; subprocess.run(['true'])",
        "os.system('true')",
        "import socket; socket.create_connection(('127.0.0.1', 9), timeout=1)",
        "import ctypes",
        "os.remove('/etc/hosts')",
    ],
)
def test_processes_network_and_native_code_are_blocked(tmp_path: Path, attack: str) -> None:
    r = run_script(f"import os\n{attack}\n", tmp_path / "box", timeout=30)
    assert not r.ok and "not allowed" in r.output


def test_timeout_kills_the_script(tmp_path: Path) -> None:
    r = run_script("import time\nwhile True: time.sleep(0.1)", tmp_path / "box", timeout=3)
    assert r.timed_out and not r.ok and r.seconds < 8


def test_cancel_stops_the_script(tmp_path: Path) -> None:
    r = run_script(
        "import time\ntime.sleep(60)", tmp_path / "box", timeout=60, should_stop=lambda: True
    )
    assert r.stopped and r.seconds < 8


def test_environment_is_scrubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALEXANDRIA_SECRET_KEY", "super-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-leak")
    r = run_script("import os\nprint(sorted(os.environ.items()))", tmp_path / "box", timeout=30)
    assert r.ok
    assert "super-secret" not in r.output and "sk-leak" not in r.output
    assert str(tmp_path / "box") in r.output  # HOME/TMPDIR point inside


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX limits")
def test_file_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.converter import sandbox

    monkeypatch.setattr(sandbox, "MAX_FILE_BYTES", 1024 * 1024)
    r = run_script(
        "open('big.bin','wb').write(b'x' * (4 * 1024 * 1024))", tmp_path / "box", timeout=30
    )
    assert not r.ok
    assert os.path.getsize(tmp_path / "box" / "big.bin") <= 1024 * 1024


def test_extract_code() -> None:
    assert extract_code("Here:\n```python\nprint(1)\n```\nthanks") == "print(1)"
    assert extract_code("```\nimport os\n```") == "import os"
    assert extract_code("I cannot do that") is None
