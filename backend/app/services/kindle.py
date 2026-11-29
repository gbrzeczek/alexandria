"""Send to Kindle building blocks (SPEC §3.7): attachment name, message, size check, image
compression and SMTP delivery. The ``send`` job (``services.sending``) puts them together.

Nothing here touches ``book.epub`` or the original: compression writes a new file.
"""

import io
import os
import re
import smtplib
import ssl
import unicodedata
import zipfile
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Protocol

from PIL import Image, UnidentifiedImageError

from app.services.job_base import JobError
from app.services.settings import SMTPConfig

MB = 1024 * 1024
SMTP_TIMEOUT_SECONDS = 60.0
# (longest side in px, JPEG/WebP quality); tried in order until the EPUB fits.
COMPRESSION_LEVELS: tuple[tuple[int, int], ...] = ((1600, 82), (1200, 72), (1000, 62), (800, 52))
_IMAGE_EXT = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
_UNSAFE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


# --- Attachment ----------------------------------------------------------------------------


def attachment_name(title: str, author: str | None, *, limit: int = 120) -> str:
    """``Bolesław Prus - Lalka.epub``: readable, NFC, without characters mail clients and file
    systems reject. Diacritics stay; the MIME header encodes them per RFC 2231."""
    first_author = (author or "").split(",")[0].strip()
    stem = f"{first_author} - {title}" if first_author else title
    stem = unicodedata.normalize("NFC", _UNSAFE.sub(" ", stem))
    stem = re.sub(r"\s+", " ", stem).strip(" .-") or "book"
    if len(stem) > limit:
        stem = stem[:limit].rstrip(" .-")
    return f"{stem}.epub"


def build_message(
    *, sender: str, recipient: str, title: str, filename: str, epub: bytes
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = title  # Kindle ignores it unless it is "convert"; useful in sent mail.
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1] or None)
    msg.set_content(f"{title}\n\nSent from Alexandria.\n")
    # Non-ASCII names become ``filename*=utf-8''…`` (RFC 2231) in the email package.
    msg.add_attachment(epub, maintype="application", subtype="epub+zip", filename=filename)
    return msg


# --- Compression ---------------------------------------------------------------------------


def _shrink(data: bytes, kind: str, max_side: int, quality: int) -> bytes | None:
    """A smaller encoding of one image in the same format, or ``None`` to keep the original."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    if getattr(img, "is_animated", False):
        return None
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    if kind == "JPEG":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.save(out, "JPEG", quality=quality, optimize=True)
    elif kind == "WEBP":
        img.save(out, "WEBP", quality=quality, method=4)
    else:
        img.save(out, "PNG", optimize=True)
    smaller = out.getvalue()
    return smaller if len(smaller) < len(data) else None


def compress_epub(src: Path, dst: Path, max_side: int, quality: int) -> int:
    """Copy ``src`` to ``dst`` with every JPEG/PNG/WebP image re-encoded smaller (same names and
    formats, so the OPF and XHTML stay valid). Returns the number of images changed."""
    changed = 0
    tmp = dst.with_name(dst.name + ".part")
    with zipfile.ZipFile(src) as zf, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for info in zf.infolist():
            if info.is_dir():
                continue
            data = zf.read(info)
            kind = _IMAGE_EXT.get(os.path.splitext(info.filename)[1].lower())
            if kind is not None and (smaller := _shrink(data, kind, max_side, quality)):
                data = smaller
                changed += 1
            stored = info.filename == "mimetype" or kind is not None
            out.writestr(info.filename, data, compress_type=zipfile.ZIP_STORED if stored else None)
    os.replace(tmp, dst)
    return changed


def fit_under(src: Path, work_dir: Path, limit_bytes: int, log: Callable[[str], None]) -> Path:
    """Shrink images level by level until the EPUB is under ``limit_bytes``.

    Returns the smallest attempt; the caller checks its size.
    """
    best = src
    for i, (side, quality) in enumerate(COMPRESSION_LEVELS):
        candidate = work_dir / f"compressed-{i}.epub"
        changed = compress_epub(src, candidate, side, quality)
        size = candidate.stat().st_size
        log(f"Images at {side}px, quality {quality}: {changed} shrunk, {size / MB:.1f} MB")
        if size < best.stat().st_size:
            best = candidate
        if size <= limit_bytes or changed == 0:
            break
    return best


# --- SMTP ----------------------------------------------------------------------------------


class SMTPLike(Protocol):
    def ehlo(self, name: str = "") -> object: ...

    def starttls(self, *, context: ssl.SSLContext | None = None) -> object: ...

    def login(self, user: str, password: str) -> object: ...

    def send_message(self, msg: EmailMessage) -> object: ...

    def quit(self) -> object: ...

    def close(self) -> None: ...


SMTPFactory = Callable[[SMTPConfig], SMTPLike]


def default_smtp_factory(config: SMTPConfig) -> SMTPLike:
    if config.security == "ssl":
        return smtplib.SMTP_SSL(
            config.host,
            config.port,
            timeout=SMTP_TIMEOUT_SECONDS,
            context=ssl.create_default_context(),
        )
    return smtplib.SMTP(config.host, config.port, timeout=SMTP_TIMEOUT_SECONDS)


def _scrub(text: str, config: SMTPConfig) -> str:
    if config.password:
        text = text.replace(config.password, "•••")
    return text


def _text(raw: bytes | str) -> str:
    message = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return " ".join(message.split())


def _reply(exc: smtplib.SMTPResponseException) -> str:
    return f"{exc.smtp_code} {_text(exc.smtp_error)}".strip()


def _connect(config: SMTPConfig, factory: SMTPFactory) -> tuple[SMTPLike, str]:
    server = f"{config.host}:{config.port}"
    try:
        smtp = factory(config)
    except (OSError, smtplib.SMTPException) as exc:
        raise JobError(_scrub(f"Could not connect to {server}: {exc}", config)) from exc
    return smtp, server


def _handshake_and_login(smtp: SMTPLike, config: SMTPConfig, server: str) -> None:
    try:
        smtp.ehlo()
        if config.security == "starttls":
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
        if config.username:
            smtp.login(config.username, config.password or "")
    except smtplib.SMTPAuthenticationError as exc:
        hint = " For Gmail, use an App Password." if "gmail" in config.host else ""
        raise JobError(
            _scrub(f"{server} refused the login ({_reply(exc)}).{hint}", config)
        ) from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise JobError(f"{server} does not support STARTTLS; choose SSL or no encryption") from exc
    except smtplib.SMTPResponseException as exc:
        raise JobError(_scrub(f"{server} answered {_reply(exc)}", config)) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise JobError(_scrub(f"Connecting to {server} failed: {exc}", config)) from exc


def _close_smtp(smtp: SMTPLike) -> None:
    try:
        smtp.quit()
    except Exception:
        smtp.close()


def test_connection(config: SMTPConfig, factory: SMTPFactory) -> None:
    """Verify SMTP connectivity, TLS and credentials without sending mail."""
    smtp, server = _connect(config, factory)
    try:
        _handshake_and_login(smtp, config, server)
    finally:
        _close_smtp(smtp)


def deliver(config: SMTPConfig, msg: EmailMessage, factory: SMTPFactory) -> None:
    """Send ``msg``; failures become ``JobError`` with a message fit for the operator."""
    smtp, server = _connect(config, factory)
    try:
        _handshake_and_login(smtp, config, server)
        smtp.send_message(msg)
    except JobError:
        raise
    except smtplib.SMTPRecipientsRefused as exc:
        reasons = "; ".join(
            f"{addr}: {code} {_text(text)}" for addr, (code, text) in exc.recipients.items()
        )
        raise JobError(_scrub(f"The server refused the recipient ({reasons})", config)) from exc
    except smtplib.SMTPSenderRefused as exc:
        raise JobError(_scrub(f"The server refused the sender ({_reply(exc)})", config)) from exc
    except smtplib.SMTPResponseException as exc:
        raise JobError(_scrub(f"{server} answered {_reply(exc)}", config)) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise JobError(_scrub(f"Sending through {server} failed: {exc}", config)) from exc
    finally:
        _close_smtp(smtp)
