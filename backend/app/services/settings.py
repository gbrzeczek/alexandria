"""Settings stored in the ``settings`` table. Secrets are Fernet-encrypted and never returned.

AI profiles (SPEC §3.3): ``ai.text`` and ``ai.vision`` each hold ``{"base_url", "model"}``; the API
key lives in a separate secret row (``ai.<kind>.api_key``) so it can be masked and rotated alone.
SMTP (SPEC §3.7) works the same way: ``smtp`` holds host, port, security, username and from_email,
the password lives in ``smtp.password``. ``kindle`` holds the attachment size limit.
"""

import json
import time
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.crypto import SecretBox, SecretError, mask
from app.models import Setting, utcnow
from app.schemas import (
    AIProfileOut,
    AIProfilePatch,
    AISettingsOut,
    AITestRequest,
    ClipsSettingsOut,
    ClipsSettingsPatch,
    ConnectionTestOut,
    KindleSettingsOut,
    KindleSettingsPatch,
    MetadataSettingsOut,
    MetadataSettingsPatch,
    SettingsOut,
    SettingsPatch,
    SMTPSettingsOut,
    SMTPSettingsPatch,
    SMTPTestRequest,
)

AIKind = Literal["text", "vision"]


@dataclass(frozen=True)
class AIProfile:
    """A resolved OpenAI-compatible endpoint. ``repr`` hides the key."""

    kind: AIKind
    base_url: str
    model: str
    api_key: str | None

    def __repr__(self) -> str:
        return f"AIProfile(kind={self.kind!r}, base_url={self.base_url!r}, model={self.model!r})"


def _get_json(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(Setting, key)
    return json.loads(row.value_json) if row else default


def _put_json(session: Session, key: str, value: Any, *, secret: bool = False) -> None:
    row = session.get(Setting, key)
    encoded = json.dumps(value, ensure_ascii=False)
    if row is None:
        session.add(Setting(key=key, value_json=encoded, is_secret=secret))
    else:
        row.value_json = encoded
        row.is_secret = secret
        row.updated_at = utcnow()


def get_secret(session: Session, box: SecretBox, key: str) -> str | None:
    token = _get_json(session, key)
    if not token:
        return None
    return box.decrypt(token)


def set_secret(session: Session, box: SecretBox, key: str, value: str | None) -> None:
    if not value:
        row = session.get(Setting, key)
        if row is not None:
            session.delete(row)
        return
    _put_json(session, key, box.encrypt(value), secret=True)


def _profile_out(session: Session, box: SecretBox, kind: AIKind) -> AIProfileOut:
    data = _get_json(session, f"ai.{kind}", {}) or {}
    try:
        key = get_secret(session, box, f"ai.{kind}.api_key")
        hint = mask(key) if key else None
    except SecretError:
        key, hint = None, "Unreadable, enter it again"
    return AIProfileOut(
        base_url=data.get("base_url"),
        model=data.get("model"),
        api_key_set=key is not None,
        api_key_hint=hint,
        configured=bool(data.get("base_url") and data.get("model")),
    )


def metadata_settings(session: Session) -> MetadataSettingsOut:
    """Enrichment preferences (key ``metadata``) with defaults for anything unset."""
    from app.services.metadata.providers import DEFAULT_ENABLED

    data = _get_json(session, "metadata", {}) or {}
    stored = data.get("providers") or {}
    providers = {name: bool(stored.get(name, on)) for name, on in DEFAULT_ENABLED.items()}
    return MetadataSettingsOut(
        providers=providers,
        lookup_on_upload=bool(data.get("lookup_on_upload", True)),
        ai_cleanup=bool(data.get("ai_cleanup", True)),
    )


def _patch_metadata(session: Session, patch: MetadataSettingsPatch) -> None:
    from app.services.metadata.providers import DEFAULT_ENABLED

    data = dict(_get_json(session, "metadata", {}) or {})
    if patch.providers is not None:
        providers = dict(data.get("providers") or {})
        for name, on in patch.providers.items():
            if name in DEFAULT_ENABLED:
                providers[name] = bool(on)
        data["providers"] = providers
    for name in ("lookup_on_upload", "ai_cleanup"):
        value = getattr(patch, name)
        if value is not None:
            data[name] = value
    _put_json(session, "metadata", data)


@dataclass(frozen=True)
class SMTPConfig:
    """Resolved SMTP transport. ``repr`` hides the password."""

    host: str
    port: int
    security: str
    username: str | None
    password: str | None
    from_email: str

    def __repr__(self) -> str:
        return (
            f"SMTPConfig(host={self.host!r}, port={self.port!r}, security={self.security!r}, "
            f"username={self.username!r}, from_email={self.from_email!r})"
        )


DEFAULT_PORTS = {"starttls": 587, "ssl": 465, "none": 25}


def _smtp_from(data: dict[str, Any]) -> str | None:
    return data.get("from_email") or (
        data["username"] if "@" in (data.get("username") or "") else None
    )


def _smtp_out(session: Session, box: SecretBox) -> SMTPSettingsOut:
    data = _get_json(session, "smtp", {}) or {}
    try:
        password = get_secret(session, box, "smtp.password")
        hint = mask(password) if password else None
    except SecretError:
        password, hint = None, "Unreadable, enter it again"
    security = data.get("security") or "starttls"
    return SMTPSettingsOut(
        host=data.get("host"),
        port=data.get("port"),
        security=security,
        username=data.get("username"),
        from_email=data.get("from_email"),
        password_set=password is not None,
        password_hint=hint,
        configured=bool(data.get("host") and _smtp_from(data)),
    )


def _patch_smtp(session: Session, box: SecretBox, patch: SMTPSettingsPatch) -> None:
    fields = patch.model_dump(exclude_unset=True)
    data = dict(_get_json(session, "smtp", {}) or {})
    for name in ("host", "port", "security", "username", "from_email"):
        if name not in fields:
            continue
        value = fields[name]
        if isinstance(value, str):
            value = value.strip() or None
        if value is None:
            data.pop(name, None)
        else:
            data[name] = value
    _put_json(session, "smtp", data)
    if "password" in fields:
        # Only surrounding whitespace is trimmed; inner spaces may belong to the password.
        raw = fields["password"] or ""
        set_secret(session, box, "smtp.password", raw.strip() or None)


def smtp_config(session: Session, box: SecretBox) -> SMTPConfig | None:
    """The usable SMTP transport, or ``None`` when it is not configured.

    Raises ``SecretError`` when the stored password no longer decrypts.
    """
    data = _get_json(session, "smtp", {}) or {}
    sender = _smtp_from(data)
    if not (data.get("host") and sender):
        return None
    security = data.get("security") or "starttls"
    return SMTPConfig(
        host=data["host"],
        port=int(data.get("port") or DEFAULT_PORTS.get(security, 587)),
        security=security,
        username=data.get("username"),
        password=get_secret(session, box, "smtp.password"),
        from_email=sender,
    )


def kindle_settings(session: Session) -> KindleSettingsOut:
    data = _get_json(session, "kindle", {}) or {}
    return KindleSettingsOut(size_limit_mb=float(data.get("size_limit_mb") or 20.0))


def _patch_kindle(session: Session, patch: KindleSettingsPatch) -> None:
    data = dict(_get_json(session, "kindle", {}) or {})
    if patch.size_limit_mb is not None:
        data["size_limit_mb"] = patch.size_limit_mb
    _put_json(session, "kindle", data)


def clips_settings(session: Session) -> ClipsSettingsOut:
    """Web clips preferences (key ``clips``); a deleted library or folder reads as unset."""
    from app.models import Folder, Library

    data = _get_json(session, "clips", {}) or {}
    library_id = data.get("library_id")
    folder_id = data.get("folder_id")
    if library_id is not None and session.get(Library, library_id) is None:
        library_id = folder_id = None
    if folder_id is not None:
        folder = session.get(Folder, folder_id)
        if folder is None or folder.library_id != library_id:
            folder_id = None
    return ClipsSettingsOut(
        library_id=library_id,
        folder_id=folder_id,
        ai_select=bool(data.get("ai_select", True)),
        auto_submit=bool(data.get("auto_submit", True)),
    )


def _patch_clips(session: Session, patch: ClipsSettingsPatch) -> None:
    from app.models import Folder, Library
    from app.services.errors import Invalid

    fields = patch.model_dump(exclude_unset=True)
    data = dict(_get_json(session, "clips", {}) or {})
    if "library_id" in fields:
        if fields["library_id"] is not None and session.get(Library, fields["library_id"]) is None:
            raise Invalid("Library not found")
        data["library_id"] = fields["library_id"]
        if "folder_id" not in fields:
            data["folder_id"] = None  # a folder belongs to the old library
    if "folder_id" in fields:
        folder_id = fields["folder_id"]
        if folder_id is not None:
            folder = session.get(Folder, folder_id)
            if folder is None or folder.library_id != data.get("library_id"):
                raise Invalid("That folder is not in the chosen library")
        data["folder_id"] = folder_id
    for name in ("ai_select", "auto_submit"):
        if fields.get(name) is not None:
            data[name] = bool(fields[name])
    _put_json(session, "clips", data)


def read(session: Session, box: SecretBox) -> SettingsOut:
    return SettingsOut(
        ai=AISettingsOut(
            text=_profile_out(session, box, "text"), vision=_profile_out(session, box, "vision")
        ),
        metadata=metadata_settings(session),
        smtp=_smtp_out(session, box),
        kindle=kindle_settings(session),
        clips=clips_settings(session),
    )


def _patch_profile(session: Session, box: SecretBox, kind: AIKind, patch: AIProfilePatch) -> None:
    fields = patch.model_dump(exclude_unset=True)
    data = dict(_get_json(session, f"ai.{kind}", {}) or {})
    for name in ("base_url", "model"):
        if name in fields:
            value = (fields[name] or "").strip() or None
            if value is None:
                data.pop(name, None)
            else:
                data[name] = value
    _put_json(session, f"ai.{kind}", data)
    if "api_key" in fields:
        set_secret(session, box, f"ai.{kind}.api_key", (fields["api_key"] or "").strip() or None)


def update(session: Session, box: SecretBox, patch: SettingsPatch) -> SettingsOut:
    if patch.ai is not None:
        if patch.ai.text is not None:
            _patch_profile(session, box, "text", patch.ai.text)
        if patch.ai.vision is not None:
            _patch_profile(session, box, "vision", patch.ai.vision)
    if patch.metadata is not None:
        _patch_metadata(session, patch.metadata)
    if patch.smtp is not None:
        _patch_smtp(session, box, patch.smtp)
    if patch.kindle is not None:
        _patch_kindle(session, patch.kindle)
    if patch.clips is not None:
        _patch_clips(session, patch.clips)
    session.commit()
    return read(session, box)


def ai_profile(session: Session, box: SecretBox, kind: AIKind) -> AIProfile | None:
    """The usable profile for ``kind``, or ``None`` when it is not configured."""
    data = _get_json(session, f"ai.{kind}", {}) or {}
    if not (data.get("base_url") and data.get("model")):
        return None
    return AIProfile(
        kind=kind,
        base_url=data["base_url"],
        model=data["model"],
        api_key=get_secret(session, box, f"ai.{kind}.api_key"),
    )


_SECURITY_LABELS = {"starttls": "STARTTLS", "ssl": "SSL/TLS", "none": "no encryption"}


def test_smtp(
    session: Session,
    box: SecretBox,
    override: SMTPTestRequest | None,
    smtp_factory: Any,
) -> ConnectionTestOut:
    """Test stored SMTP settings (optionally merged with unsaved draft fields)."""
    from app.services import kindle
    from app.services.job_base import JobError

    data = dict(_get_json(session, "smtp", {}) or {})
    password: str | None = None
    password_unreadable = False
    try:
        password = get_secret(session, box, "smtp.password")
    except SecretError:
        password_unreadable = True

    if override is not None:
        fields = override.model_dump(exclude_unset=True)
        for name in ("host", "port", "security", "username", "from_email"):
            if name not in fields:
                continue
            value = fields[name]
            if isinstance(value, str):
                value = value.strip() or None
            if value is None:
                data.pop(name, None)
            else:
                data[name] = value
        if "password" in fields:
            raw = fields["password"] or ""
            password = raw.strip() or None
            password_unreadable = False

    if not data.get("host"):
        return ConnectionTestOut(ok=False, message="Enter an SMTP server first.")
    if password_unreadable:
        return ConnectionTestOut(
            ok=False, message="Stored SMTP password cannot be decrypted; enter it again."
        )

    security = data.get("security") or "starttls"
    config = SMTPConfig(
        host=data["host"],
        port=int(data.get("port") or DEFAULT_PORTS.get(security, 587)),
        security=security,
        username=data.get("username"),
        password=password,
        from_email=_smtp_from(data) or "",
    )
    started = time.monotonic()
    try:
        kindle.test_connection(config, smtp_factory)
    except JobError as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        return ConnectionTestOut(ok=False, message=str(exc), latency_ms=elapsed)
    elapsed = int((time.monotonic() - started) * 1000)
    label = _SECURITY_LABELS.get(config.security, config.security)
    return ConnectionTestOut(
        ok=True,
        message=f"Connected to {config.host}:{config.port} ({label})",
        latency_ms=elapsed,
    )


def test_ai(
    session: Session,
    box: SecretBox,
    req: AITestRequest,
    llm_factory: Any,
) -> ConnectionTestOut:
    """Test a text or vision AI profile (stored or merged with unsaved draft fields)."""
    from app.services.converter.llm import scrub
    from app.services.job_base import JobError

    data = dict(_get_json(session, f"ai.{req.kind}", {}) or {})
    api_key: str | None = None
    key_unreadable = False
    try:
        api_key = get_secret(session, box, f"ai.{req.kind}.api_key")
    except SecretError:
        key_unreadable = True

    fields = req.model_dump(exclude_unset=True)
    for name in ("base_url", "model"):
        if name not in fields:
            continue
        value = (fields[name] or "").strip() or None
        if value is None:
            data.pop(name, None)
        else:
            data[name] = value
    if "api_key" in fields:
        api_key = (fields["api_key"] or "").strip() or None
        key_unreadable = False

    if not data.get("base_url") or not data.get("model"):
        return ConnectionTestOut(ok=False, message="Enter both a base URL and a model name first.")
    if key_unreadable:
        return ConnectionTestOut(
            ok=False, message="Stored API key cannot be decrypted; enter it again."
        )

    profile = AIProfile(
        kind=req.kind,
        base_url=data["base_url"],
        model=data["model"],
        api_key=api_key,
    )
    started = time.monotonic()
    try:
        client = llm_factory(profile)
        client.complete(
            [{"role": "user", "content": "Reply with OK."}],
            max_tokens=8,
            temperature=0.0,
        )
    except JobError as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        return ConnectionTestOut(
            ok=False,
            message=scrub(str(exc), profile.api_key),
            latency_ms=elapsed,
            model=profile.model,
        )
    except Exception as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        return ConnectionTestOut(
            ok=False,
            message=scrub(f"Connection test failed: {exc}", profile.api_key)[:300],
            latency_ms=elapsed,
            model=profile.model,
        )
    elapsed = int((time.monotonic() - started) * 1000)
    return ConnectionTestOut(
        ok=True,
        message=f"Connected to {profile.model}",
        latency_ms=elapsed,
        model=profile.model,
    )
