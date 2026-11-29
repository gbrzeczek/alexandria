"""Encryption of secrets at rest (SMTP password, AI API keys) with Fernet.

The key comes from ``ALEXANDRIA_SECRET_KEY`` or, when unset, from ``<data>/.secret_key``, which is
generated on first use with owner-only permissions. Any string works as ``ALEXANDRIA_SECRET_KEY``:
a value that is not already a Fernet key is stretched into one with SHA-256.
"""

import base64
import binascii
import hashlib
import hmac
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class SecretError(Exception):
    """A stored secret could not be decrypted (wrong or rotated key)."""


def _as_fernet_key(raw: str) -> bytes:
    candidate = raw.strip().encode()
    try:
        if len(base64.urlsafe_b64decode(candidate)) == 32:
            return candidate
    except (binascii.Error, ValueError):
        pass
    return base64.urlsafe_b64encode(hashlib.sha256(candidate).digest())


def load_or_create_key(env_key: str | None, key_file: Path) -> bytes:
    if env_key:
        return _as_fernet_key(env_key)
    if key_file.exists():
        return _as_fernet_key(key_file.read_text())
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(key)
    return key


class SecretBox:
    def __init__(self, key: bytes) -> None:
        self._key = key
        self._fernet = Fernet(key)

    def derive_key(self, purpose: bytes) -> bytes:
        """Derive a domain-separated 32-byte key (e.g. for HMAC session signing)."""
        return hmac.new(self._key, purpose, hashlib.sha256).digest()

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise SecretError("Stored secret cannot be decrypted with the current key") from exc

    def __repr__(self) -> str:  # never leak key material through reprs/logs
        return "SecretBox(***)"


def mask(secret: str) -> str:
    """``sk-abcdef…4f2a`` style hint: a short prefix and the last four characters."""
    if len(secret) <= 8:
        return "•" * len(secret)
    prefix = secret[: secret.find("-", 0, 6) + 1] if "-" in secret[:6] else ""
    return f"{prefix}…{secret[-4:]}"
