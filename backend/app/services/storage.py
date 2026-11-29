"""Content-addressed file storage under ``<data>/files/<sha256>/``.

``original.<ext>`` is written once and made read-only; nothing in Alexandria modifies it.
Derived files (``book.epub``, ``cover.webp``) live next to it.
"""

import hashlib
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

CHUNK = 1024 * 1024
READ_ONLY = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH


class TooLarge(Exception):
    pass


@dataclass
class StagedFile:
    path: Path
    sha256: str
    size: int


class Storage:
    def __init__(self, files_dir: Path, tmp_dir: Path) -> None:
        self.files_dir = files_dir
        self.tmp_dir = tmp_dir

    def ensure_dirs(self) -> None:
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    def asset_dir(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise ValueError("invalid sha256")
        return self.files_dir / sha256

    def original_path(self, sha256: str, fmt: str) -> Path:
        return self.asset_dir(sha256) / f"original.{fmt}"

    def stage(self, stream: BinaryIO, max_bytes: int) -> StagedFile:
        """Copy an upload to a temp file while hashing it."""
        self.ensure_dirs()
        digest = hashlib.sha256()
        size = 0
        fd, tmp_name = tempfile.mkstemp(dir=self.tmp_dir, prefix="upload-")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                while chunk := stream.read(CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        raise TooLarge
                    digest.update(chunk)
                    out.write(chunk)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return StagedFile(tmp, digest.hexdigest(), size)

    def commit(self, staged: StagedFile, fmt: str) -> Path:
        """Move a staged file into place as the immutable original (no-op if it exists)."""
        target = self.original_path(staged.sha256, fmt)
        if target.exists() or not staged.path.exists():
            staged.path.unlink(missing_ok=True)
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged.path, target)
        target.chmod(READ_ONLY)
        return target

    def discard(self, staged: StagedFile) -> None:
        staged.path.unlink(missing_ok=True)

    def remove_asset(self, sha256: str) -> None:
        """Delete an asset directory. Callers must ensure no ``books`` row references it."""
        shutil.rmtree(self.asset_dir(sha256), ignore_errors=True)
