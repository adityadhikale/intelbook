"""SupabaseStorageFileStore against a small stand-in for the Storage API (no network)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.storage import file_store as module
from app.storage.file_store import (
    FileStoreError,
    FileStoreUnavailableError,
    LocalFileStore,
    SupabaseStorageFileStore,
    file_store,
)
from main import create_app
from tests.conftest import make_settings

KEY = "sb_secret_test"
PATH = "ib-reports/CCL-000001/2026/r1.pdf"
PREFIX = "https://ref.supabase.co/storage/v1/object/"
SUPABASE = {
    "file_store": "supabase",
    "supabase_url": "https://ref.supabase.co/",
    "supabase_secret_key": KEY,
}


class _Response(io.BytesIO):
    status = 200


class Storage:
    """Answers as Supabase does: HTTP 400 with the real status inside the body."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.requests: list[urllib.request.Request] = []
        self.public = False
        self.overwrites = False
        self.fail: list[Exception] = []

    def _error(self, status: int, inner: str, message: str = "x") -> urllib.error.HTTPError:
        body = json.dumps({"statusCode": inner, "error": "x", "message": message}).encode()
        return urllib.error.HTTPError("u", status, "x", Message(), io.BytesIO(body))

    def open(self, request: urllib.request.Request, timeout: float) -> _Response:
        self.requests.append(request)
        if self.fail:
            raise self.fail.pop(0)
        where = request.full_url.removeprefix(PREFIX)
        if where.startswith("public/"):
            if self.public:
                return _Response(b"open")
            raise self._error(400, "404")
        if request.get_header("Apikey") != KEY:
            raise self._error(400, "403")
        if request.get_method() == "POST":
            if where in self.files and not self.overwrites:
                raise self._error(400, "409")
            assert isinstance(request.data, bytes)
            self.files[where] = request.data
            return _Response(b"{}")
        name = where.removeprefix("authenticated/")
        if name not in self.files:
            raise self._error(400, "404")
        return _Response(self.files[name])


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> Storage:
    fake = Storage()
    monkeypatch.setattr(module, "_OPENER", fake)
    return fake


@pytest.fixture
def store(tmp_path: Path, storage: Storage) -> SupabaseStorageFileStore:
    found = file_store(make_settings(tmp_path, **SUPABASE))
    assert isinstance(found, SupabaseStorageFileStore)
    return found


def test_the_settings_choose_the_store(tmp_path: Path) -> None:
    assert isinstance(file_store(make_settings(tmp_path)), LocalFileStore)


async def test_a_file_comes_back_and_is_never_overwritten(
    store: SupabaseStorageFileStore, storage: Storage
) -> None:
    assert await store.put(PATH, b"one", "application/pdf") == PATH
    sent = storage.requests[0]
    assert sent.full_url == PREFIX + PATH
    assert sent.get_header("X-upsert") == "false"
    assert sent.get_header("Content-type") == "application/pdf"
    assert sent.get_header("Authorization") is None  # a secret key is not a bearer token
    with pytest.raises(FileStoreError, match="never overwritten"):
        await store.put(PATH, b"two", "application/pdf")
    assert await store.get(PATH) == b"one"


async def test_missing_is_not_the_same_as_unavailable(
    store: SupabaseStorageFileStore, storage: Storage
) -> None:
    with pytest.raises(FileStoreError, match="not found") as missing:
        await store.get(PATH)
    assert not isinstance(missing.value, FileStoreUnavailableError)
    for inner in ("403", "500"):
        storage.fail = [storage._error(400, inner)]
        with pytest.raises(FileStoreUnavailableError):
            await store.get(PATH)
    storage.fail = [urllib.error.HTTPError("u", 502, "x", Message(), io.BytesIO(b"<html>"))]
    with pytest.raises(FileStoreUnavailableError, match="502"):
        await store.put(PATH, b"x", "application/pdf")


async def test_a_missing_bucket_is_a_wrong_set_up_not_a_missing_file(
    store: SupabaseStorageFileStore, storage: Storage
) -> None:
    for call in (store.get(PATH), store.put(PATH, b"x", "application/pdf")):
        storage.fail = [storage._error(400, "404", "Bucket not found")]
        with pytest.raises(FileStoreUnavailableError, match="bucket not found"):
            await call


async def test_no_answer_does_not_count_as_private(
    store: SupabaseStorageFileStore, storage: Storage
) -> None:
    assert await store.is_public(PATH) is False
    storage.fail = [storage._error(503, "503")]
    with pytest.raises(FileStoreUnavailableError):
        await store.is_public(PATH)


async def test_a_redirect_is_not_followed() -> None:
    """Over real HTTP: the key must not travel to the address in the redirect."""
    paths: list[str] = []

    class Redirects(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            paths.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200 if self.path == "/other" else 302)
            self.send_header("Location", "/other")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST = _answer  # noqa: N815

        def log_message(self, *args: object) -> None:
            return None

    with ThreadingHTTPServer(("127.0.0.1", 0), Redirects) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        store = SupabaseStorageFileStore(f"http://127.0.0.1:{server.server_port}", KEY, "s" * 32)
        try:
            with pytest.raises(FileStoreUnavailableError, match="302"):
                await store.put(PATH, b"x", "application/pdf")
            with pytest.raises(FileStoreUnavailableError, match="302"):
                await store.get(PATH)
        finally:
            server.shutdown()
    assert len(paths) == 2 and "/other" not in paths


async def test_a_dropped_read_is_tried_once_more_but_a_write_is_not(
    store: SupabaseStorageFileStore, storage: Storage
) -> None:
    await store.put(PATH, b"one", "application/pdf")
    storage.fail = [ConnectionResetError()]
    assert await store.get(PATH) == b"one"
    storage.fail = [ConnectionResetError(), TimeoutError()]
    with pytest.raises(FileStoreUnavailableError):
        await store.get(PATH)
    sent = len(storage.requests)
    storage.fail = [ConnectionResetError()]
    with pytest.raises(FileStoreUnavailableError):
        await store.put("ib-reports/CCL-000001/2026/r2.pdf", b"x", "application/pdf")
    assert len(storage.requests) == sent + 1


async def test_unsafe_paths_never_leave(store: SupabaseStorageFileStore, storage: Storage) -> None:
    for path in ("ib-uploads/../x", "other/x", "ib-uploads/a?b"):
        with pytest.raises(FileStoreError):
            await store.get(path)
        with pytest.raises(FileStoreError):
            await store.put(path, b"x", "x")
    assert storage.requests == []


async def test_the_older_key_is_sent_as_a_bearer_token_too(storage: Storage) -> None:
    store = SupabaseStorageFileStore("https://ref.supabase.co", "eyJold", "s" * 32)
    with pytest.raises(FileStoreError):
        await store.get(PATH)
    assert storage.requests[0].get_header("Authorization") == "Bearer eyJold"


async def test_the_browser_gets_reports_from_intelbook_only(
    tmp_path: Path, storage: Storage
) -> None:
    app = create_app(make_settings(tmp_path, **SUPABASE))
    store = app.state.file_store
    await store.put(PATH, b"%PDF-", "application/pdf")
    url = await store.signed_url(PATH, 60, "CCL-000001.pdf")
    assert url.startswith("/api/v1/intelbook/files/ib-reports/")
    assert KEY not in url and "supabase" not in url
    client = TestClient(app)
    assert client.get(url).content == b"%PDF-"
    assert client.get(url.replace("sig=", "sig=0")).status_code == 403
    storage.fail = [TimeoutError(), TimeoutError()]
    assert client.get(url).status_code == 503
    storage.files.clear()
    assert client.get(url).status_code == 404


def _check(monkeypatch: pytest.MonkeyPatch, settings: Any) -> int:
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    return cli.main(["check-storage"])


def test_check_storage(
    tmp_path: Path, storage: Storage, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    settings = make_settings(tmp_path, **SUPABASE)
    assert _check(monkeypatch, settings) == 0
    assert "both buckets are private" in capsys.readouterr().out
    assert len(storage.files) == 2
    storage.public = storage.overwrites = True
    assert _check(monkeypatch, settings) == 1
    out = capsys.readouterr().out
    assert out.count("PUBLIC") == 2 and out.count("could be overwritten") == 2
    assert KEY not in out
    assert _check(monkeypatch, make_settings(tmp_path)) == 1
