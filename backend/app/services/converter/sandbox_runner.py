"""Executed as ``python -I sandbox_runner.py script.py`` inside the sandbox work directory.

Imports the allowed libraries first, then installs a ``sys.addaudithook`` hook (which cannot be
removed from Python code) that refuses:

* opening any file for writing outside the work directory, and deleting, renaming, chmod-ing or
  creating directories outside it;
* network access, subprocesses, ``fork``/``exec`` and loading native code through ``ctypes``.

PyMuPDF writes files from C, below the audit layer, so its save methods are wrapped to check paths
too. This is defence in depth on top of the subprocess, scrubbed environment, resource limits and
read-only original; it guards against sloppy or misguided generated code, not a determined attacker.
"""

import contextlib
import os
import sys

ROOT = os.path.realpath(os.getcwd())


def _inside(path: object) -> bool:
    if isinstance(path, int):  # file descriptors were opened through a checked path
        return True
    if not isinstance(path, (str, bytes, os.PathLike)):
        return True
    p = os.fsdecode(path)
    real = os.path.realpath(p if os.path.isabs(p) else os.path.join(ROOT, p))
    return real == ROOT or real.startswith(ROOT + os.sep)


def _deny(what: str) -> None:
    raise PermissionError(f"sandbox: {what} is not allowed")


# Preload what generated scripts may use, before the hook blocks native loading.
import json  # noqa: E402,F401
import re  # noqa: E402,F401

try:
    import pymupdf

    def _guard(cls: type, name: str) -> None:
        orig = getattr(cls, name, None)
        if orig is None:
            return

        def checked(self, filename=None, *args, **kwargs):  # type: ignore[no-untyped-def]
            if filename is not None and not _inside(filename):
                _deny(f"writing {filename!s}")
            return orig(self, filename, *args, **kwargs)

        setattr(cls, name, checked)

    for _cls, _names in (
        (pymupdf.Document, ("save", "ez_save")),
        (pymupdf.Pixmap, ("save", "pil_save", "writeImage", "writePNG")),
    ):
        for _n in _names:
            _guard(_cls, _n)
except ImportError:  # pragma: no cover
    pass
for _mod in (
    "pdfplumber",
    "bs4",
    "ebooklib",
    "ebooklib.epub",
    "PIL.Image",
    "lxml.etree",
    "zipfile",
):
    with contextlib.suppress(ImportError):
        __import__(_mod)

_PATH_EVENTS = {
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.replace": (0, 1),
    "os.link": (0, 1),
    "os.symlink": (1,),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.chflags": (0,),
    "os.lchmod": (0,),
    "os.lchown": (0,),
    "os.truncate": (0,),
    "os.utime": (0,),
    "os.setxattr": (0,),
    "os.removexattr": (0,),
    "shutil.rmtree": (0,),
    "shutil.move": (0, 1),
    "shutil.copyfile": (1,),
    "shutil.copytree": (1,),
    "shutil.chown": (0,),
}
_BLOCKED = {
    "socket.connect": "network access",
    "socket.bind": "network access",
    "socket.getaddrinfo": "network access",
    "socket.sendto": "network access",
    "socket.sendmsg": "network access",
    "urllib.Request": "network access",
    "subprocess.Popen": "starting processes",
    "os.system": "starting processes",
    "os.exec": "starting processes",
    "os.posix_spawn": "starting processes",
    "os.spawn": "starting processes",
    "os.fork": "starting processes",
    "os.forkpty": "starting processes",
    "os.startfile": "starting processes",
    "pty.spawn": "starting processes",
    "ctypes.dlopen": "loading native code",
    "ctypes.dlsym": "loading native code",
    "ctypes.cdata": "raw memory access",
}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _hook(event: str, args: tuple) -> None:  # type: ignore[type-arg]
    if event == "open":
        path, mode, flags = (*args, None, None, 0)[:3]
        writing = bool(mode and any(c in str(mode) for c in "wax+")) or bool(
            (flags or 0) & _WRITE_FLAGS
        )
        if writing and not _inside(path):
            _deny(f"writing {path!s}")
        return
    if event in _PATH_EVENTS:
        for i in _PATH_EVENTS[event]:
            if i < len(args) and not _inside(args[i]):
                _deny(f"{event} on {args[i]!s}")
        return
    reason = _BLOCKED.get(event)
    if reason:
        _deny(reason)
    if event == "import" and args and str(args[0]).split(".")[0] in {"ctypes", "_ctypes"}:
        _deny("importing ctypes")


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: sandbox_runner.py script.py", file=sys.stderr)
        sys.exit(2)
    script = os.path.join(ROOT, sys.argv[1])
    with open(script, encoding="utf-8") as fh:
        code = compile(fh.read(), "script.py", "exec")
    sys.argv = ["script.py"]
    sys.path[:0] = []  # the work directory is deliberately not importable
    sys.addaudithook(_hook)
    exec(code, {"__name__": "__main__", "__file__": "script.py"})


if __name__ == "__main__":
    main()
