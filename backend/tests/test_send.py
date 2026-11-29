"""Send to Kindle (SPEC §3.7): targets, SMTP settings, the ``send`` job and delivery history.

SMTP is always a fake; nothing here opens a socket.
"""

import email
import email.policy
import io
import json
import os
import smtplib
import zipfile
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from app.models import Job, SendLog, Setting
from app.services import kindle
from app.services.settings import SMTPConfig
from app.services.worker import Worker
from tests.conftest import API, Api
from tests.epubs import PANGRAM, make_epub, xhtml

PASSWORD = "abcd efgh ijkl mnop"


class FakeSMTP:
    """Stands in for ``smtplib.SMTP``: records the conversation and the messages."""

    sent: list[EmailMessage]
    fail_login: bool = False
    fail_send: Exception | None = None

    def __init__(self, config: SMTPConfig) -> None:
        self.config = config
        self.calls: list[str] = []
        FakeSMTP.instances.append(self)

    instances: list["FakeSMTP"] = []  # noqa: RUF012

    def ehlo(self, name: str = "") -> None:
        self.calls.append("ehlo")

    def starttls(self, *, context: object = None) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")
        assert password == PASSWORD
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, f"5.7.8 Bad credentials {password}".encode())

    def send_message(self, msg: EmailMessage) -> None:
        if FakeSMTP.fail_send is not None:
            raise FakeSMTP.fail_send
        self.calls.append("send")
        FakeSMTP.sent.append(msg)

    def quit(self) -> None:
        self.calls.append("quit")

    def close(self) -> None:
        pass


@pytest.fixture
def smtp(app: FastAPI) -> type[FakeSMTP]:
    FakeSMTP.sent = []
    FakeSMTP.instances = []
    FakeSMTP.fail_login = False
    FakeSMTP.fail_send = None
    app.state.send_handler.smtp_factory = FakeSMTP
    return FakeSMTP


def setup_smtp(api: Api, **extra: Any) -> dict[str, Any]:
    body = {
        "host": "smtp.gmail.com",
        "port": 587,
        "security": "starttls",
        "username": "me@gmail.com",
        "password": PASSWORD,
        "from_email": "me@gmail.com",
        **extra,
    }
    r = api.c.patch(f"{API}/settings", json={"smtp": body})
    assert r.status_code == 200, r.text
    return r.json()


def target(api: Api, name: str = "Paperwhite", address: str = "pw@kindle.com") -> dict[str, Any]:
    r = api.c.post(f"{API}/kindle-targets", json={"name": name, "email": address})
    assert r.status_code == 201, r.text
    return r.json()


def epub_bytes(tmp_path: Path, title: str = "Lalka", *, image: bytes | None = None) -> bytes:
    extra = {"OEBPS/images/plate.jpg": image} if image else None
    body = f"<p>{PANGRAM}</p>" + ('<img src="images/plate.jpg" alt=""/>' if image else "")
    path = make_epub(
        tmp_path / f"{title}-{len(image or b'')}.epub",
        {"index.xhtml": xhtml(body)},
        title=title,
        extra=extra,
    )
    return path.read_bytes()


def ready_book(api: Api, worker: Worker, library_id: int, tmp_path: Path, **kw: Any) -> int:
    name = kw.pop("filename", "Bolesław Prus - Lalka.epub")
    book_id = api.add_book(library_id, name, epub_bytes(tmp_path, **kw))
    worker.drain()
    r = api.c.get(f"{API}/books/{book_id}")
    assert r.json()["asset"]["epub_ready"], r.json()
    return book_id


def send(api: Api, book_id: int, **body: Any) -> Any:
    return api.c.post(f"{API}/books/{book_id}/send", json=body)


def attachment(msg: EmailMessage) -> tuple[str, bytes, str]:
    parsed = email.message_from_bytes(msg.as_bytes(), policy=email.policy.default)
    (part,) = list(parsed.iter_attachments())  # type: ignore[attr-defined]
    raw_header = next(line for line in msg.as_string().splitlines() if "filename" in line)
    return part.get_filename(), part.get_content(), raw_header


def opf_title(epub: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(epub)) as z:
        opf = z.read("OEBPS/content.opf").decode()
    return opf.split("<dc:title>")[1].split("</dc:title>")[0]


def noisy_jpeg(size: tuple[int, int] = (1800, 2600)) -> bytes:
    img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=95)
    return out.getvalue()


# --- Targets & settings --------------------------------------------------------------------


def test_targets_crud_and_library_default(api: Api) -> None:
    a, b = api.library("Domowa"), api.library("Praca")
    pw = target(api)
    # The first Kindle becomes every library's default.
    libs = {lib["id"]: lib for lib in api.c.get(f"{API}/libraries").json()}
    assert libs[a["id"]]["default_kindle_target_id"] == pw["id"]
    assert libs[b["id"]]["default_kindle_target_id"] == pw["id"]

    oasis = target(api, "Oasis", "oasis@kindle.com")
    assert (
        api.c.patch(
            f"{API}/libraries/{b['id']}", json={"default_kindle_target_id": oasis["id"]}
        ).json()["default_kindle_target_id"]
        == oasis["id"]
    )
    assert (
        api.c.patch(
            f"{API}/libraries/{b['id']}", json={"default_kindle_target_id": 999}
        ).status_code
        == 404
    )

    listed = {t["name"]: t for t in api.c.get(f"{API}/kindle-targets").json()}
    assert [lib["name"] for lib in listed["Paperwhite"]["default_for"]] == ["Domowa"]
    assert [lib["name"] for lib in listed["Oasis"]["default_for"]] == ["Praca"]

    assert target_post(api, "Dup", "PW@kindle.com").status_code == 409
    assert target_post(api, "Bad", "not-an-email").status_code == 422

    r = api.c.patch(f"{API}/kindle-targets/{oasis['id']}", json={"name": "Oasis (Praca)"})
    assert r.status_code == 200 and r.json()["name"] == "Oasis (Praca)"

    assert api.c.delete(f"{API}/kindle-targets/{oasis['id']}").status_code == 204
    libs = {lib["id"]: lib for lib in api.c.get(f"{API}/libraries").json()}
    assert libs[b["id"]]["default_kindle_target_id"] is None
    assert api.c.delete(f"{API}/kindle-targets/{oasis['id']}").status_code == 404


def target_post(api: Api, name: str, address: str) -> Any:
    return api.c.post(f"{API}/kindle-targets", json={"name": name, "email": address})


def test_smtp_settings_are_encrypted_and_masked(app: FastAPI, api: Api) -> None:
    out = setup_smtp(api)["smtp"]
    assert out == {
        "host": "smtp.gmail.com",
        "port": 587,
        "security": "starttls",
        "username": "me@gmail.com",
        "from_email": "me@gmail.com",
        "password_set": True,
        "password_hint": "…mnop",
        "configured": True,
    }
    assert PASSWORD not in api.c.get(f"{API}/settings").text
    with app.state.db.sessionmaker() as s:
        row = s.get(Setting, "smtp.password")
        assert row is not None and row.is_secret and PASSWORD not in row.value_json
        assert all(PASSWORD not in r.value_json for r in s.scalars(select(Setting)))

    # Omitted fields stay, "" clears.
    out = api.c.patch(f"{API}/settings", json={"smtp": {"port": 465, "security": "ssl"}}).json()
    assert out["smtp"]["password_set"] and out["smtp"]["port"] == 465
    out = api.c.patch(f"{API}/settings", json={"smtp": {"password": ""}}).json()
    assert not out["smtp"]["password_set"]
    bad = api.c.patch(f"{API}/settings", json={"smtp": {"host": "https://smtp.gmail.com"}})
    assert bad.status_code == 422
    assert (
        api.c.patch(f"{API}/settings", json={"kindle": {"size_limit_mb": 0.1}}).status_code == 422
    )


def test_unreadable_smtp_password_is_reported(app: FastAPI, api: Api) -> None:
    setup_smtp(api)
    with app.state.db.sessionmaker() as s:
        row = s.get(Setting, "smtp.password")
        assert row is not None
        row.value_json = json.dumps("gAAAA-not-a-token")
        s.commit()
    out = api.c.get(f"{API}/settings").json()["smtp"]
    assert out["password_hint"] == "Unreadable, enter it again" and not out["password_set"]


# --- Pre-flight ----------------------------------------------------------------------------


def test_send_preflight_errors(api: Api, worker: Worker, tmp_path: Path, smtp: Any) -> None:
    lib = api.library("Domowa")
    book = ready_book(api, worker, lib["id"], tmp_path)
    assert send(api, book).status_code == 422  # no Kindle, no default
    pw = target(api)
    r = send(api, book)
    assert r.status_code == 409 and "SMTP" in r.json()["detail"]
    setup_smtp(api)
    pending = api.add_book(lib["id"], "notes.txt", b"plain text " * 20)
    worker.drain()  # Calibre is not installed in tests: conversion fails
    r = send(api, pending)
    assert r.status_code == 409 and "convert" in r.json()["detail"]
    assert send(api, book, kindle_target_id=999).status_code == 404

    assert send(api, book).status_code == 202  # library default
    r = send(api, book, kindle_target_id=pw["id"])
    assert r.status_code == 409 and "Already on its way" in r.json()["detail"]
    assert smtp.sent == []  # nothing is sent inside the request


# --- The job -------------------------------------------------------------------------------


def test_send_job_mails_a_sanitized_copy(
    app: FastAPI, api: Api, worker: Worker, tmp_path: Path, smtp: Any
) -> None:
    lib = api.library("Domowa")
    book = ready_book(api, worker, lib["id"], tmp_path)
    api.c.patch(f"{API}/books/{book}", json={"title": "Lalka: tom I/II", "author": "Bolesław Prus"})
    worker.drain()  # write-back
    pw = target(api)
    setup_smtp(api)

    r = send(api, book, kindle_target_id=pw["id"])
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["type"] == "send" and job["status"] == "queued"
    assert job["payload"]["kindle_target_id"] == pw["id"]
    jobs = api.c.get(f"{API}/jobs").json()
    assert jobs["items"][0]["id"] == job["id"] and jobs["active"] == 1

    worker.drain()
    detail = api.c.get(f"{API}/jobs/{job['id']}").json()
    assert detail["status"] == "succeeded", detail["log_text"]
    (conn,) = smtp.instances
    assert conn.calls == ["ehlo", "starttls", "ehlo", "login:me@gmail.com", "send", "quit"]
    (msg,) = smtp.sent
    assert msg["To"] == "pw@kindle.com" and msg["From"] == "me@gmail.com"
    name, data, header = attachment(msg)
    assert name == "Bolesław Prus - Lalka tom I II.epub"
    assert "filename*=utf-8''Boles%C5%82aw%20Prus" in header  # RFC 2231
    assert opf_title(data) == "Lalka: tom I/II"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        doc = z.read("OEBPS/index.xhtml").decode("utf-8")
    assert doc.startswith('<?xml version="1.0" encoding="utf-8"?>')
    assert '<meta charset="utf-8"' in doc and "Zażółć gęślą jaźń" in doc
    assert detail["result"]["filename"] == name
    assert PASSWORD not in detail["log_text"]

    (log,) = api.c.get(f"{API}/books/{book}/send-logs").json()["items"]
    assert log["status"] == "sent" and log["target_name"] == "Paperwhite"
    assert log["recipient"] == "pw@kindle.com" and log["file_size_bytes"] == len(data)
    assert log["job_id"] == job["id"] and not log["compressed"]

    (listed,) = api.books(lib["id"])
    assert listed["last_sent_at"] is not None
    assert [(s["target_name"], s["status"]) for s in listed["sends"]] == [("Paperwhite", "sent")]
    assert [b["id"] for b in api.books(lib["id"], sent=True)] == [book]
    assert api.books(lib["id"], sent=False) == []
    assert api.c.get(f"{API}/books/{book}").json()["sends"][0]["status"] == "sent"
    last = api.c.get(f"{API}/kindle-targets").json()[0]["last_send"]
    assert last["book_title"] == "Lalka: tom I/II"


def test_each_library_mails_its_own_metadata(
    app: FastAPI, api: Api, worker: Worker, tmp_path: Path, smtp: Any
) -> None:
    home, work = api.library("Domowa"), api.library("Praca")
    book_a = ready_book(api, worker, home["id"], tmp_path)
    copied = api.c.post(f"{API}/books/{book_a}/copy", json={"target_library_id": work["id"]})
    book_b = copied.json()["id"]
    api.c.patch(f"{API}/books/{book_a}", json={"title": "Lalka (wydanie domowe)"})
    api.c.patch(f"{API}/books/{book_b}", json={"title": "Lalka — egzemplarz służbowy"})
    worker.drain()  # write-backs: book.epub now carries the last writer's title
    detail = api.c.get(f"{API}/books/{book_a}").json()
    epub = app.state.storage.asset_dir(detail["asset"]["original_sha256"]) / "book.epub"
    shared_before = epub.read_bytes()
    assert opf_title(shared_before) == "Lalka — egzemplarz służbowy"

    pw = target(api)
    setup_smtp(api)
    assert send(api, book_a, kindle_target_id=pw["id"]).status_code == 202
    assert send(api, book_b, kindle_target_id=pw["id"]).status_code == 202
    worker.drain()
    titles = [opf_title(attachment(m)[1]) for m in smtp.sent]
    assert titles == ["Lalka (wydanie domowe)", "Lalka — egzemplarz służbowy"]
    assert epub.read_bytes() == shared_before  # the shared file is not rewritten by sending


def test_size_limit_and_image_compression(
    app: FastAPI, api: Api, worker: Worker, tmp_path: Path, smtp: Any
) -> None:
    lib = api.library("Domowa")
    app.state.settings.max_upload_bytes = 64 * 1024 * 1024
    book = ready_book(api, worker, lib["id"], tmp_path, image=noisy_jpeg())
    size = api.c.get(f"{API}/books/{book}").json()["asset"]["epub_size_bytes"]
    assert size > 1.2 * kindle.MB
    pw = target(api)
    setup_smtp(api)
    api.c.patch(f"{API}/settings", json={"kindle": {"size_limit_mb": 1}})

    job = send(api, book, kindle_target_id=pw["id"]).json()
    worker.drain()
    failed = api.c.get(f"{API}/jobs/{job['id']}").json()
    assert failed["status"] == "failed" and "over the 1 MB limit" in failed["error_message"]
    assert smtp.sent == []
    (log,) = api.c.get(f"{API}/books/{book}/send-logs").json()["items"]
    assert log["status"] == "failed" and log["file_size_bytes"] > kindle.MB
    assert "Shrink images" in log["error_message"]

    job = send(api, book, kindle_target_id=pw["id"], compress_if_needed=True).json()
    worker.drain()
    done = api.c.get(f"{API}/jobs/{job['id']}").json()
    assert done["status"] == "succeeded", done["log_text"]
    (msg,) = smtp.sent
    data = attachment(msg)[1]
    assert len(data) <= kindle.MB
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        plate = Image.open(io.BytesIO(z.read("OEBPS/images/plate.jpg")))
        assert plate.format == "JPEG" and max(plate.size) <= 1600
    logs = api.c.get(f"{API}/books/{book}/send-logs").json()["items"]
    assert [(entry["status"], entry["compressed"]) for entry in logs] == [
        ("sent", True),
        ("failed", False),
    ]
    stored = app.state.storage.asset_dir(
        api.c.get(f"{API}/books/{book}").json()["asset"]["original_sha256"]
    )
    assert (stored / "book.epub").stat().st_size == size  # the stored EPUB is untouched


def test_compression_keeps_names_and_formats(tmp_path: Path) -> None:
    png = io.BytesIO()
    Image.frombytes("RGB", (900, 900), os.urandom(900 * 900 * 3)).save(png, "PNG")
    src = make_epub(
        tmp_path / "in.epub",
        {"a.xhtml": xhtml("<p>x</p>")},
        extra={"OEBPS/a.jpg": noisy_jpeg((2000, 1000)), "OEBPS/b.png": png.getvalue()},
    )
    dst = tmp_path / "out.epub"
    assert kindle.compress_epub(src, dst, 800, 60) == 2
    with zipfile.ZipFile(dst) as z:
        assert z.namelist()[0] == "mimetype"
        assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert Image.open(io.BytesIO(z.read("OEBPS/a.jpg"))).size == (800, 400)
        assert Image.open(io.BytesIO(z.read("OEBPS/b.png"))).format == "PNG"
    assert dst.stat().st_size < src.stat().st_size


def test_smtp_failure_is_logged_and_retry_sends_again(
    app: FastAPI, api: Api, worker: Worker, tmp_path: Path, smtp: Any
) -> None:
    lib = api.library("Domowa")
    book = ready_book(api, worker, lib["id"], tmp_path)
    target(api)
    setup_smtp(api)
    smtp.fail_login = True
    job = send(api, book).json()
    worker.drain()
    failed = api.c.get(f"{API}/jobs/{job['id']}").json()
    assert failed["status"] == "failed"
    assert "refused the login (535 5.7.8 Bad credentials •••)" in failed["error_message"]
    assert "App Password" in failed["error_message"]
    assert PASSWORD not in failed["error_message"] and PASSWORD not in failed["log_text"]
    (log,) = api.c.get(f"{API}/books/{book}/send-logs").json()["items"]
    assert log["status"] == "failed" and PASSWORD not in log["error_message"]
    assert api.books(lib["id"], sent=True) == []
    assert api.books(lib["id"])[0]["sends"][0]["status"] == "failed"

    smtp.fail_login = False
    smtp.fail_send = smtplib.SMTPRecipientsRefused({"pw@kindle.com": (550, b"No such user")})
    api.c.post(f"{API}/jobs/{job['id']}/retry")
    worker.drain()
    assert (
        "refused the recipient (pw@kindle.com: 550 No such user)"
        in api.c.get(f"{API}/jobs/{job['id']}").json()["error_message"]
    )

    smtp.fail_send = None
    api.c.post(f"{API}/jobs/{job['id']}/retry")
    worker.drain()
    statuses = [e["status"] for e in api.c.get(f"{API}/books/{book}/send-logs").json()["items"]]
    assert statuses == ["sent", "failed", "failed"]
    assert len(smtp.sent) == 1


def test_connection_error_and_restart_never_resends(
    app: FastAPI, api: Api, worker: Worker, tmp_path: Path, smtp: Any
) -> None:
    lib = api.library("Domowa")
    book = ready_book(api, worker, lib["id"], tmp_path)
    target(api)
    setup_smtp(api, security="ssl", port=465)

    def refuse(_config: SMTPConfig) -> Any:
        raise ConnectionRefusedError(61, "Connection refused")

    app.state.send_handler.smtp_factory = refuse
    job = send(api, book).json()
    worker.drain()
    assert (
        api.c.get(f"{API}/jobs/{job['id']}")
        .json()["error_message"]
        .startswith("Could not connect to smtp.gmail.com:465")
    )

    # A job that already delivered (crash before it finished) is not sent twice.
    app.state.send_handler.smtp_factory = smtp
    job = send(api, book).json()
    with app.state.db.sessionmaker() as s:
        s.add(SendLog(book_id=book, status="sent", job_id=job["id"], recipient="pw@kindle.com"))
        s.commit()
    worker.drain()
    assert api.c.get(f"{API}/jobs/{job['id']}").json()["status"] == "succeeded"
    assert smtp.sent == []


def test_bulk_send(app: FastAPI, api: Api, worker: Worker, tmp_path: Path, smtp: Any) -> None:
    lib = api.library("Domowa")
    a = ready_book(api, worker, lib["id"], tmp_path, title="Lalka", filename="Lalka.epub")
    b = ready_book(api, worker, lib["id"], tmp_path, title="Solaris", filename="Solaris.epub")
    pending = api.add_book(lib["id"], "notes.txt", b"plain text " * 20)
    worker.drain()

    r = api.bulk(lib["id"], book_ids=[a, b], action="send")
    assert r.status_code == 422  # no Kindle yet
    pw = target(api)
    r = api.bulk(lib["id"], book_ids=[a, b], action="send")
    assert r.status_code == 409  # no SMTP yet
    setup_smtp(api)

    r = api.bulk(lib["id"], book_ids=[a, b, pending], action="send", kindle_target_id=pw["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["affected"] == [a, b]
    assert [s["book_id"] for s in body["skipped"]] == [pending]
    assert smtp.sent == []
    worker.drain()
    assert sorted(opf_title(attachment(m)[1]) for m in smtp.sent) == ["Lalka", "Solaris"]

    with app.state.db.sessionmaker() as s:
        assert s.scalar(select(Job).where(Job.type == "send", Job.status != "succeeded")) is None


def test_send_logs_api(api: Api, worker: Worker, tmp_path: Path, smtp: Any) -> None:
    lib = api.library("Domowa")
    book = ready_book(api, worker, lib["id"], tmp_path)
    pw = target(api)
    oasis = target(api, "Oasis", "oasis@kindle.com")
    setup_smtp(api)
    send(api, book, kindle_target_id=pw["id"])
    send(api, book, kindle_target_id=oasis["id"])
    worker.drain()
    page = api.c.get(f"{API}/send-logs").json()
    assert page["total"] == 2
    assert {e["target_name"] for e in page["items"]} == {"Paperwhite", "Oasis"}
    only = api.c.get(f"{API}/send-logs", params={"kindle_target_id": oasis["id"]}).json()
    assert [e["recipient"] for e in only["items"]] == ["oasis@kindle.com"]
    badges = api.c.get(f"{API}/books/{book}").json()["sends"]
    assert {b["target_name"] for b in badges} == {"Paperwhite", "Oasis"}

    # Removing a Kindle keeps its history under the address it went to.
    api.c.delete(f"{API}/kindle-targets/{oasis['id']}")
    items = api.c.get(f"{API}/books/{book}/send-logs").json()["items"]
    gone = next(e for e in items if e["recipient"] == "oasis@kindle.com")
    assert gone["target_name"] is None and gone["kindle_target_id"] is None
    assert api.c.get(f"{API}/books/999/send-logs").status_code == 404


def test_attachment_name() -> None:
    assert (
        kindle.attachment_name("Lalka", "Bolesław Prus, Jan Nowak") == "Bolesław Prus - Lalka.epub"
    )
    assert kindle.attachment_name('Co? "Gdzie" <kiedy>', None) == "Co Gdzie kiedy.epub"
    # NFD input comes out NFC
    assert kindle.attachment_name("Żółw", None) == "Żółw.epub"
    assert len(kindle.attachment_name("x" * 400, None)) == 125
    assert kindle.attachment_name("...", None) == "book.epub"


def test_original_can_be_shown_inline(api: Api) -> None:
    lib = api.library("Domowa")
    book = api.add_book(lib["id"], "skan.pdf", b"%PDF-1.4 fake")
    attached = api.c.get(f"{API}/books/{book}/files/original")
    assert attached.headers["content-disposition"].startswith("attachment")
    shown = api.c.get(f"{API}/books/{book}/files/original", params={"inline": "true"})
    assert shown.headers["content-disposition"].startswith("inline")
    assert shown.headers["content-type"] == "application/pdf"
