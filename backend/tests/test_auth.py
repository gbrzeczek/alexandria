"""Single-operator authentication (SPEC §3.8): setup, sessions, route guards, rate limits."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services import auth as auth_service
from tests.conftest import API


def _make_client(tmp_path: Path, **overrides: object) -> tuple[TestClient, object]:
    settings = Settings(
        data_dir=tmp_path / "data",
        static_dir=None,
        worker_concurrency=0,
        enrich_on_upload=False,
        **overrides,  # type: ignore[arg-type]
    )
    app = create_app(settings)
    return TestClient(app), app


def test_first_run_setup_none_mode(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    with client:
        st = client.get(f"{API}/auth/status").json()
        assert st["setup_required"] is True
        assert st["enabled"] is False

        r = client.post(f"{API}/auth/setup", json={"mode": "none"})
        assert r.status_code == 200
        assert r.json()["setup_required"] is False
        assert r.json()["enabled"] is False
        assert r.json()["mode"] == "none"

        # Repeating setup is rejected.
        assert (
            client.post(
                f"{API}/auth/setup", json={"mode": "password", "password": "longpassword"}
            ).status_code
            == 409
        )

        # API remains open.
        assert client.get(f"{API}/libraries").status_code == 200


def test_password_setup_protects_routes_and_manages_sessions(tmp_path: Path) -> None:
    client, app = _make_client(tmp_path)
    with client:
        # Short passwords are rejected.
        r = client.post(f"{API}/auth/setup", json={"mode": "password", "password": "short"})
        assert r.status_code == 422

        # Valid setup enables auth and sets the session cookie.
        r = client.post(f"{API}/auth/setup", json={"mode": "password", "password": "correct horse"})
        assert r.status_code == 200
        assert r.json()["enabled"] is True
        assert r.json()["authenticated"] is True
        assert auth_service.COOKIE_NAME in client.cookies
        set_cookie = r.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=lax" in set_cookie

        # Create a library + book while signed in.
        lib = client.post(f"{API}/libraries", json={"name": "Private"}).json()
        assert client.get(f"{API}/auth/me").status_code == 200

        # A second unauthenticated client is blocked on all protected routes.
        with TestClient(app) as anon:
            assert anon.get(f"{API}/health").status_code == 200
            st = anon.get(f"{API}/auth/status").json()
            assert st["enabled"] is True
            assert st["authenticated"] is False
            assert anon.get(f"{API}/auth/me").status_code == 401
            assert anon.get(f"{API}/libraries").status_code == 401
            assert anon.get(f"{API}/libraries/{lib['id']}/books").status_code == 401
            assert anon.get(f"{API}/settings").status_code == 401
            assert anon.get(f"{API}/jobs").status_code == 401

            # Tampered cookie is rejected.
            anon.cookies.set(auth_service.COOKIE_NAME, "tampered.cookie")
            assert anon.get(f"{API}/libraries").status_code == 401

            # Wrong password fails with 401; correct password signs in.
            assert anon.post(f"{API}/auth/login", json={"password": "wrong"}).status_code == 401
            ok = anon.post(f"{API}/auth/login", json={"password": "correct horse"})
            assert ok.status_code == 200
            assert ok.json()["authenticated"] is True
            assert anon.get(f"{API}/libraries").status_code == 200

            # Logout clears the cookie and revokes access.
            assert anon.post(f"{API}/auth/logout").status_code == 204
            assert anon.get(f"{API}/libraries").status_code == 401


def test_password_change_revokes_other_sessions_and_disable_works(tmp_path: Path) -> None:
    client1, app = _make_client(tmp_path)
    with client1:
        client1.post(f"{API}/auth/setup", json={"mode": "password", "password": "first-password"})
        with TestClient(app) as client2:
            assert (
                client2.post(f"{API}/auth/login", json={"password": "first-password"}).status_code
                == 200
            )
            assert client2.get(f"{API}/libraries").status_code == 200

            # Changing password requires current password.
            bad = client1.patch(
                f"{API}/auth/settings",
                json={"current_password": "nope", "new_password": "second-password"},
            )
            assert bad.status_code == 401

            ok = client1.patch(
                f"{API}/auth/settings",
                json={"current_password": "first-password", "new_password": "second-password"},
            )
            assert ok.status_code == 200
            # client1 got a fresh cookie; client2's older session_version is now invalid.
            assert client1.get(f"{API}/libraries").status_code == 200
            assert client2.get(f"{API}/libraries").status_code == 401

            # Turning off password mode requires current password and opens API again.
            off = client1.patch(
                f"{API}/auth/settings",
                json={"mode": "none", "current_password": "second-password"},
            )
            assert off.status_code == 200
            assert off.json()["enabled"] is False
            assert client2.get(f"{API}/libraries").status_code == 200


def test_env_override_and_rate_limiting(tmp_path: Path) -> None:
    # ALEXANDRIA_AUTH_MODE=none skips setup and prevents switching mode.
    client_none, _ = _make_client(tmp_path / "none", auth_mode="none")
    with client_none:
        st = client_none.get(f"{API}/auth/status").json()
        assert st["setup_required"] is False
        assert st["locked_by_env"] is True
        assert (
            client_none.patch(
                f"{API}/auth/settings", json={"mode": "password", "new_password": "longpassword"}
            ).status_code
            == 409
        )

    # ALEXANDRIA_AUTH_MODE=password forces password setup and locks out API until set.
    client_pw, app_pw = _make_client(
        tmp_path / "pw",
        auth_mode="password",
        auth_rate_limit_max=3,
        auth_rate_limit_window_seconds=60,
    )
    with client_pw:
        st = client_pw.get(f"{API}/auth/status").json()
        assert st["enabled"] is True
        assert st["setup_required"] is True
        assert st["locked_by_env"] is True
        assert client_pw.get(f"{API}/libraries").status_code == 401
        assert client_pw.post(f"{API}/auth/setup", json={"mode": "none"}).status_code == 409

        assert (
            client_pw.post(
                f"{API}/auth/setup", json={"mode": "password", "password": "secret-pass"}
            ).status_code
            == 200
        )

        # Rate-limit kicks in after 3 failed login attempts.
        with TestClient(app_pw) as attacker:
            for _ in range(3):
                assert (
                    attacker.post(f"{API}/auth/login", json={"password": "bad"}).status_code == 401
                )
            blocked = attacker.post(f"{API}/auth/login", json={"password": "secret-pass"})
            assert blocked.status_code == 429
            assert int(blocked.headers["retry-after"]) >= 1
