import json
import stat
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.crypto import SecretBox, load_or_create_key, mask
from app.main import create_app
from app.models import Setting
from app.services.converter.llm import scrub
from tests.conftest import API, Api

KEY = "sk-abcdef0123456789secret4f2a"


def patch(api: Api, **profile: object) -> dict:
    r = api.c.patch(f"{API}/settings", json={"ai": {"text": profile}})
    assert r.status_code == 200, r.text
    return r.json()


def test_defaults_are_unconfigured(api: Api) -> None:
    body = api.c.get(f"{API}/settings").json()
    for kind in ("text", "vision"):
        assert body["ai"][kind] == {
            "base_url": None,
            "model": None,
            "api_key_set": False,
            "api_key_hint": None,
            "configured": False,
        }


def test_api_key_is_masked_and_encrypted_at_rest(api: Api, client: TestClient) -> None:
    body = patch(api, base_url="https://api.deepseek.com/", model="deepseek-chat", api_key=KEY)
    text = body["ai"]["text"]
    assert text["base_url"] == "https://api.deepseek.com"
    assert text["api_key_set"] and text["api_key_hint"] == "sk-…4f2a" and text["configured"]
    assert KEY not in json.dumps(body)
    assert KEY not in api.c.get(f"{API}/settings").text

    app = client.app
    with app.state.db.sessionmaker() as s:  # type: ignore[attr-defined]
        row = s.get(Setting, "ai.text.api_key")
        assert row is not None and row.is_secret
        assert KEY not in row.value_json
        assert app.state.secret_box.decrypt(json.loads(row.value_json)) == KEY  # type: ignore[attr-defined]
        plain = s.get(Setting, "ai.text")
        assert plain is not None and not plain.is_secret and KEY not in plain.value_json


def test_omitting_key_keeps_it_and_empty_clears_it(api: Api) -> None:
    patch(api, base_url="https://api.deepseek.com", model="deepseek-chat", api_key=KEY)
    body = patch(api, model="deepseek-reasoner")
    assert body["ai"]["text"]["model"] == "deepseek-reasoner" and body["ai"]["text"]["api_key_set"]
    body = patch(api, api_key="")
    assert not body["ai"]["text"]["api_key_set"] and body["ai"]["text"]["configured"]
    body = patch(api, base_url=None)
    assert not body["ai"]["text"]["configured"]


def test_invalid_base_url_rejected(api: Api) -> None:
    r = api.c.patch(f"{API}/settings", json={"ai": {"text": {"base_url": "ftp://x"}}})
    assert r.status_code == 422


def test_key_file_is_generated_private_and_reused(tmp_path: Path) -> None:
    path = tmp_path / ".secret_key"
    key = load_or_create_key(None, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_or_create_key(None, path) == key
    token = SecretBox(key).encrypt("hasło-żółć")
    assert SecretBox(load_or_create_key(None, path)).decrypt(token) == "hasło-żółć"


def test_env_key_wins_and_any_string_works(tmp_path: Path) -> None:
    real = Fernet.generate_key().decode()
    assert load_or_create_key(real, tmp_path / "k") == real.encode()
    derived = load_or_create_key("my passphrase", tmp_path / "k")
    assert SecretBox(derived).decrypt(SecretBox(derived).encrypt("x")) == "x"
    assert not (tmp_path / "k").exists()


def test_rotated_key_reports_unreadable_secret(tmp_path: Path) -> None:
    def run(secret: str) -> dict:
        s = Settings(data_dir=tmp_path / "d", worker_concurrency=0, secret_key=secret)
        with TestClient(create_app(s)) as c:
            if secret == "first":
                c.patch(f"{API}/settings", json={"ai": {"text": {"api_key": KEY}}})
            return c.get(f"{API}/settings").json()["ai"]["text"]

    run("first")
    text = run("second")
    assert not text["api_key_set"] and text["api_key_hint"] == "Unreadable, enter it again"


def test_mask_and_scrub() -> None:
    assert mask("sk-or-v1-abcdef91c0") == "sk-…91c0"
    assert mask("plainkey12345") == "…2345"
    assert mask("short") == "•••••"
    assert "secret4f2a" not in scrub(f"Incorrect API key provided: {KEY}", KEY)
    assert "***" in scrub(f"key ...{KEY[-8:]} invalid", KEY)
    assert repr(SecretBox(Fernet.generate_key())) == "SecretBox(***)"
