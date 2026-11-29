"""Connection test endpoints: POST /settings/test-smtp and POST /settings/test-ai."""

import smtplib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.converter.llm import ChatResult
from app.services.job_base import JobError
from app.services.settings import AIProfile, SMTPConfig
from tests.conftest import API


class _StubSMTP:
    fail: Exception | None = None
    last_config: SMTPConfig | None = None

    def __init__(self, config: SMTPConfig) -> None:
        _StubSMTP.last_config = config
        self.calls: list[str] = []

    def ehlo(self, name: str = "") -> None:
        self.calls.append("ehlo")

    def starttls(self, *, context: object = None) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")
        if _StubSMTP.fail is not None:
            raise _StubSMTP.fail

    def send_message(self, msg: object) -> None:
        raise AssertionError("test-smtp must never send mail")

    def quit(self) -> None:
        self.calls.append("quit")

    def close(self) -> None:
        pass


class _StubChat:
    def __init__(self, profile: AIProfile, *, error: Exception | None = None) -> None:
        self.model = profile.model
        self._error = error

    def complete(self, messages: list[dict[str, object]], **_kwargs: object) -> ChatResult:
        if self._error is not None:
            raise self._error
        return ChatResult(text="OK", tokens=5)


def test_smtp_connection_saved_draft_and_scrubbed_errors(app: FastAPI, client: TestClient) -> None:
    _StubSMTP.fail = None
    _StubSMTP.last_config = None
    app.state.send_handler.smtp_factory = _StubSMTP

    # Unconfigured returns ok=False clearly.
    r = client.post(f"{API}/settings/test-smtp", json={})
    assert r.status_code == 200
    assert r.json()["ok"] is False

    # Save SMTP settings and test saved config.
    secret_pw = "super-secret-app-pw"
    client.patch(
        f"{API}/settings",
        json={
            "smtp": {
                "host": "smtp.gmail.com",
                "port": 587,
                "security": "starttls",
                "username": "reader@gmail.com",
                "password": secret_pw,
            }
        },
    )
    r = client.post(f"{API}/settings/test-smtp", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "smtp.gmail.com:587" in body["message"]
    assert body["latency_ms"] is not None
    assert _StubSMTP.last_config is not None
    assert _StubSMTP.last_config.password == secret_pw

    # Unsaved host override still uses stored password when password is omitted.
    r = client.post(
        f"{API}/settings/test-smtp",
        json={"host": "mail.example.com", "port": 465, "security": "ssl"},
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert _StubSMTP.last_config.host == "mail.example.com"
    assert _StubSMTP.last_config.password == secret_pw

    # Auth failure scrubs password from the message.
    _StubSMTP.fail = smtplib.SMTPAuthenticationError(535, f"Bad login {secret_pw}".encode())
    r = client.post(f"{API}/settings/test-smtp", json={})
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert secret_pw not in r.json()["message"]
    assert "App Password" in r.json()["message"]


def test_ai_connection_saved_draft_and_scrubbed_errors(app: FastAPI, client: TestClient) -> None:
    seen: list[AIProfile] = []
    next_error: list[Exception | None] = [None]

    def factory(profile: AIProfile) -> _StubChat:
        seen.append(profile)
        return _StubChat(profile, error=next_error[0])

    app.state.convert_handler.llm_factory = factory

    # Unconfigured profile returns ok=False.
    r = client.post(f"{API}/settings/test-ai", json={"kind": "text"})
    assert r.status_code == 200
    assert r.json()["ok"] is False

    # Save a profile and test it.
    secret_key = "sk-live-secret-9999"
    client.patch(
        f"{API}/settings",
        json={
            "ai": {
                "text": {
                    "base_url": "https://api.deepseek.com",
                    "model": "deepseek-chat",
                    "api_key": secret_key,
                }
            }
        },
    )
    r = client.post(f"{API}/settings/test-ai", json={"kind": "text"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["model"] == "deepseek-chat"
    assert seen[-1].api_key == secret_key

    # Unsaved model draft overrides saved model while reusing stored key.
    r = client.post(f"{API}/settings/test-ai", json={"kind": "text", "model": "deepseek-reasoner"})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert seen[-1].model == "deepseek-reasoner"
    assert seen[-1].api_key == secret_key

    # Errors scrub the API key.
    next_error[0] = JobError(f"AI provider error: invalid token {secret_key}")
    r = client.post(f"{API}/settings/test-ai", json={"kind": "text"})
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert secret_key not in r.json()["message"]
