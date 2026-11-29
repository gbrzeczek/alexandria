"""Opt-in single-operator authentication (SPEC §3.8).

Passwords are hashed with scrypt and stored encrypted in SQLite ``settings``. Sessions are signed
``HttpOnly``, ``SameSite=Lax`` cookies bound to a monotonically increasing ``session_version`` so
changing the password or disabling auth immediately revokes existing cookies.
"""

import base64
import hashlib
import hmac
import json
import math
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import SecretBox, SecretError
from app.models import Setting, utcnow
from app.schemas import AuthMode, AuthStatusOut
from app.services.errors import Conflict, Invalid, Unauthorized
from app.services.settings import get_secret, set_secret

COOKIE_NAME = "alexandria_session"
MIN_PASSWORD_LENGTH = 8
AUTH_KEY = "auth"
PASSWORD_HASH_KEY = "auth.password_hash"
_SESSION_PURPOSE = b"alexandria-session-v1"

# Standard OWASP-aligned scrypt parameters (16 MiB memory, ~40 ms on an i3).
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


# --- Password hashing ----------------------------------------------------------------------


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    b_salt = base64.urlsafe_b64encode(salt).decode("ascii")
    b_dk = base64.urlsafe_b64encode(dk).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b_salt}${b_dk}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, b_salt, b_dk = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        salt = base64.urlsafe_b64decode(b_salt.encode("ascii"))
        expected = base64.urlsafe_b64decode(b_dk.encode("ascii"))
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected)


def _validate_password(password: str | None) -> str:
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise Invalid(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    return password


# --- Signed session cookies ----------------------------------------------------------------


def sign_session(
    box: SecretBox, session_version: int, ttl_seconds: int, *, now: float | None = None
) -> str:
    now_ts = time.time() if now is None else now
    payload = json.dumps(
        {"exp": int(now_ts + ttl_seconds), "v": session_version}, separators=(",", ":")
    ).encode("utf-8")
    b_payload = base64.urlsafe_b64encode(payload)
    sig = hmac.new(box.derive_key(_SESSION_PURPOSE), b_payload, hashlib.sha256).digest()
    b_sig = base64.urlsafe_b64encode(sig)
    return f"{b_payload.decode('ascii')}.{b_sig.decode('ascii')}"


def verify_session(
    box: SecretBox, token: str | None, expected_version: int, *, now: float | None = None
) -> bool:
    if not token or "." not in token:
        return False
    parts = token.split(".", 1)
    b_payload = parts[0].encode("ascii")
    b_sig = parts[1].encode("ascii")
    expected_sig = base64.urlsafe_b64encode(
        hmac.new(box.derive_key(_SESSION_PURPOSE), b_payload, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(b_sig, expected_sig):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(b_payload).decode("utf-8"))
        exp = int(data["exp"])
        version = int(data["v"])
    except (ValueError, KeyError, TypeError):
        return False
    now_ts = time.time() if now is None else now
    return version == expected_version and exp > now_ts


# --- Login rate limiter --------------------------------------------------------------------


class LoginRateLimiter:
    """Per-IP sliding-window tracker for failed login attempts."""

    def __init__(
        self,
        *,
        max_attempts: int = 10,
        window_seconds: int = 300,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_attempts = max(1, max_attempts)
        self.window_seconds = max(1, window_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._attempts: dict[str, deque[float]] = {}

    def _prune(self, ip: str, now: float) -> deque[float]:
        q = self._attempts.get(ip)
        if q is None:
            return deque()
        cutoff = now - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            self._attempts.pop(ip, None)
        return q

    def retry_after(self, ip: str) -> int | None:
        with self._lock:
            now = self._clock()
            q = self._prune(ip, now)
            if len(q) >= self.max_attempts:
                return max(1, math.ceil(q[0] + self.window_seconds - now))
            return None

    def record_failure(self, ip: str) -> None:
        with self._lock:
            now = self._clock()
            q = self._prune(ip, now)
            q.append(now)
            self._attempts[ip] = q

    def reset(self, ip: str) -> None:
        with self._lock:
            self._attempts.pop(ip, None)


# --- Stored auth state ---------------------------------------------------------------------


def _read_auth_row(session: Session) -> dict[str, Any]:
    row = session.get(Setting, AUTH_KEY)
    if row is None:
        return {}
    try:
        data = json.loads(row.value_json)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _write_auth_row(session: Session, data: dict[str, Any]) -> None:
    encoded = json.dumps(data, ensure_ascii=False)
    row = session.get(Setting, AUTH_KEY)
    if row is None:
        session.add(Setting(key=AUTH_KEY, value_json=encoded, is_secret=False))
    else:
        row.value_json = encoded
        row.is_secret = False
        row.updated_at = utcnow()


def _stored_password_hash(session: Session, box: SecretBox) -> str | None:
    try:
        return get_secret(session, box, PASSWORD_HASH_KEY)
    except SecretError:
        return None


def _session_version(row: dict[str, Any]) -> int:
    try:
        return int(row.get("session_version", 1))
    except (TypeError, ValueError):
        return 1


def _ttl_seconds(settings: Settings) -> int:
    return max(60, settings.session_ttl_days * 86400)


# --- Public service API --------------------------------------------------------------------


def status(
    session: Session, box: SecretBox, settings: Settings, token: str | None = None
) -> AuthStatusOut:
    row = _read_auth_row(session)
    pw_hash = _stored_password_hash(session, box)
    password_set = pw_hash is not None
    version = _session_version(row)

    if settings.auth_mode == "none":
        return AuthStatusOut(
            mode="none",
            enabled=False,
            setup_required=False,
            authenticated=True,
            locked_by_env=True,
            password_set=password_set,
        )

    if settings.auth_mode == "password":
        setup_required = not password_set
        authenticated = password_set and verify_session(box, token, version)
        return AuthStatusOut(
            mode="password",
            enabled=True,
            setup_required=setup_required,
            authenticated=authenticated,
            locked_by_env=True,
            password_set=password_set,
        )

    db_mode = row.get("mode")
    if db_mode not in ("password", "none"):
        return AuthStatusOut(
            mode="none",
            enabled=False,
            setup_required=True,
            authenticated=True,
            locked_by_env=False,
            password_set=password_set,
        )
    if db_mode == "none":
        return AuthStatusOut(
            mode="none",
            enabled=False,
            setup_required=False,
            authenticated=True,
            locked_by_env=False,
            password_set=password_set,
        )
    setup_required = not password_set
    authenticated = password_set and verify_session(box, token, version)
    return AuthStatusOut(
        mode="password",
        enabled=True,
        setup_required=setup_required,
        authenticated=authenticated,
        locked_by_env=False,
        password_set=password_set,
    )


def setup(
    session: Session,
    box: SecretBox,
    settings: Settings,
    mode: AuthMode,
    password: str | None,
) -> tuple[AuthStatusOut, str | None]:
    current = status(session, box, settings)
    if not current.setup_required:
        raise Conflict("Initial setup has already been completed")
    if settings.auth_mode == "password" and mode != "password":
        raise Conflict("Password authentication is required by ALEXANDRIA_AUTH_MODE")

    version = _session_version(_read_auth_row(session))
    token: str | None = None
    if mode == "password":
        pw = _validate_password(password)
        set_secret(session, box, PASSWORD_HASH_KEY, hash_password(pw))
        _write_auth_row(session, {"mode": "password", "session_version": version})
        token = sign_session(box, version, _ttl_seconds(settings))
    else:
        set_secret(session, box, PASSWORD_HASH_KEY, None)
        _write_auth_row(session, {"mode": "none", "session_version": version})
    session.commit()
    return status(session, box, settings, token), token


def login(
    session: Session, box: SecretBox, settings: Settings, password: str
) -> tuple[AuthStatusOut, str]:
    current = status(session, box, settings)
    if not current.enabled:
        raise Invalid("Password authentication is not enabled")
    pw_hash = _stored_password_hash(session, box)
    if not pw_hash or not verify_password(password, pw_hash):
        raise Unauthorized("Incorrect password")
    version = _session_version(_read_auth_row(session))
    token = sign_session(box, version, _ttl_seconds(settings))
    return status(session, box, settings, token), token


def update_settings(
    session: Session,
    box: SecretBox,
    settings: Settings,
    *,
    mode: AuthMode | None,
    current_password: str | None,
    new_password: str | None,
) -> tuple[AuthStatusOut, str | None, bool]:
    """Update authentication mode and/or password.

    Returns ``(new_status, new_cookie_token, should_clear_cookie)``.
    """
    current = status(session, box, settings)
    target_mode: AuthMode = mode or current.mode
    if mode is not None and mode != current.mode and current.locked_by_env:
        raise Conflict("Authentication mode is locked by ALEXANDRIA_AUTH_MODE")

    row = _read_auth_row(session)
    version = _session_version(row)
    pw_hash = _stored_password_hash(session, box)

    # Disabling password auth requires confirming the current password.
    if current.enabled and target_mode == "none":
        if pw_hash and (not current_password or not verify_password(current_password, pw_hash)):
            raise Unauthorized("Current password is incorrect")
        version += 1
        set_secret(session, box, PASSWORD_HASH_KEY, None)
        _write_auth_row(session, {"mode": "none", "session_version": version})
        session.commit()
        return status(session, box, settings), None, True

    # Enabling password auth from none: requires a new password.
    if not current.enabled and target_mode == "password":
        pw = _validate_password(new_password)
        version += 1
        set_secret(session, box, PASSWORD_HASH_KEY, hash_password(pw))
        _write_auth_row(session, {"mode": "password", "session_version": version})
        session.commit()
        token = sign_session(box, version, _ttl_seconds(settings))
        return status(session, box, settings, token), token, False

    # Changing password while already in password mode.
    if current.enabled and new_password is not None:
        if pw_hash and (not current_password or not verify_password(current_password, pw_hash)):
            raise Unauthorized("Current password is incorrect")
        pw = _validate_password(new_password)
        version += 1
        set_secret(session, box, PASSWORD_HASH_KEY, hash_password(pw))
        _write_auth_row(session, {"mode": "password", "session_version": version})
        session.commit()
        token = sign_session(box, version, _ttl_seconds(settings))
        return status(session, box, settings, token), token, False

    return current, None, False
