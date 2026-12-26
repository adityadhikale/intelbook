"""Stage 1 hosting (PLAN.md §21.0): the Resend sender, the proxy secret and the staging and
prod settings that go with them."""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import redact_text
from app.services.email import EmailMessage, EmailSendError, ResendEmailSender
from main import create_app
from tests.conftest import make_settings

BASE = "/api/v1/intelbook"
SECRET = "s" * 40


def _prod_values() -> dict[str, Any]:
    return {
        "environment": "prod",
        "database_url": "postgresql+asyncpg://ib_app:x@db.example/postgres",
        "signed_url_secret": "x" * 40,
        "jwt_secret": "j" * 40,
        "field_encryption_key": base64.b64encode(os.urandom(32)).decode(),
        "pan_hash_key": base64.b64encode(os.urandom(32)).decode(),
        "email_sender": "resend",
        "resend_api_key": "re_test_key",
        "email_from": "IntelBook <no-reply@intelbook.crest.test>",
        "proxy_secret": SECRET,
        "allowed_hosts": ["ib-api.example.test"],
        "web_origin": "https://intelbook.crest.test",
        "file_store": "supabase",
        "supabase_url": "https://ref.supabase.co",
        "supabase_secret_key": "sb_secret_test",
    }


def test_prod_settings_need_resend_key_sender_and_proxy_secret(tmp_path: Path) -> None:
    values = _prod_values()
    assert make_settings(tmp_path, **values).is_production_like
    with pytest.raises(ValidationError, match="IB_RESEND_API_KEY"):
        make_settings(tmp_path, **(values | {"resend_api_key": None}))
    with pytest.raises(ValidationError, match="IB_EMAIL_FROM"):
        make_settings(tmp_path, **(values | {"email_from": "IntelBook <no-reply@localhost>"}))
    with pytest.raises(ValidationError, match="IB_PROXY_SECRET must be set"):
        make_settings(tmp_path, **(values | {"proxy_secret": None}))
    with pytest.raises(ValidationError, match="32\\+ characters"):
        make_settings(tmp_path, **(values | {"proxy_secret": "short"}))


def test_supabase_files_need_a_url_and_a_key(tmp_path: Path) -> None:
    values = _prod_values()
    for wrong in ({"supabase_url": None}, {"supabase_secret_key": None}):
        with pytest.raises(ValidationError, match="IB_SUPABASE_URL and"):
            make_settings(tmp_path, **(values | wrong))
    for url in ("http://ref.supabase.co", "https://ref.supabase.co/storage/v1"):
        with pytest.raises(ValidationError, match="https://<project>"):
            make_settings(tmp_path, **(values | {"supabase_url": url}))
    with pytest.raises(ValidationError, match="local file store"):
        make_settings(tmp_path, **(values | {"file_store": "local"}))
    with pytest.raises(ValidationError, match="IB_WEB_ORIGIN"):
        make_settings(tmp_path, **(values | {"web_origin": "http://127.0.0.1:3000"}))


def test_a_key_with_a_line_break_is_refused_and_not_shown(tmp_path: Path) -> None:
    for name in ("supabase_secret_key", "resend_api_key"):
        with pytest.raises(ValidationError, match="line break") as error:
            make_settings(tmp_path, **(_prod_values() | {name: "hidden\nvalue"}))
        assert "hidden" not in str(error.value)
    assert "abc" not in redact_text("Invalid header value b'sb_secret_abc_123'")


def test_the_worker_gets_every_setting_it_checks() -> None:
    """render.yaml: a worker whose settings are not complete stops at the start."""
    infra = Path(__file__).parents[3] / "infra"
    text = "".join(
        (infra / name).read_text("utf-8") for name in ("render.yaml", "render-prod.yaml")
    )
    services = {
        part.split("name: ", 1)[1].split("\n", 1)[0]: part
        for part in text.split("\n  - type: ")[1:]
    }
    for env in ("staging", "prod"):
        api, worker = services[f"ib-api-{env}"], services[f"ib-worker-{env}"]
        keys = {
            n
            for n in re.findall(r"- key: (IB_\w+)", api)
            if "MIGRATION" not in n and "_DB_" not in n
        }
        assert keys == set(re.findall(r"- key: (IB_\w+)", worker))
        assert f"value: {env}\n" in worker
        copied = re.findall(
            r"- key: (\w+)\n +fromService:\n +name: ([\w-]+)\n +type: web\n +envVarKey: (\w+)",
            worker,
        )
        assert len(copied) == 12
        assert all(key == source and name == f"ib-api-{env}" for key, name, source in copied)


def test_resend_needs_a_key_in_any_environment(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="IB_RESEND_API_KEY"):
        make_settings(tmp_path, email_sender="resend")


@pytest.fixture
def guarded(tmp_path: Path) -> TestClient:
    settings: Settings = make_settings(tmp_path, proxy_secret=SECRET)
    return TestClient(create_app(settings))


def test_requests_without_the_proxy_secret_are_refused(guarded: TestClient) -> None:
    response = guarded.post(f"{BASE}/auth/token", json={"email": "a@b.test", "password": "x"})
    assert response.status_code == 403
    assert response.json()["isSuccess"] is False
    assert response.headers["X-Content-Type-Options"] == "nosniff"  # still wrapped
    wrong = guarded.get(f"{BASE}/auth/me", headers={"X-IB-Proxy-Secret": "t" * 40})
    assert wrong.status_code == 403


def test_requests_with_the_proxy_secret_pass(guarded: TestClient) -> None:
    response = guarded.get(f"{BASE}/auth/me", headers={"X-IB-Proxy-Secret": SECRET})
    assert response.status_code == 401  # reached the API: not signed in


def test_health_stays_open_for_the_host(guarded: TestClient) -> None:
    assert guarded.get(f"{BASE}/health").status_code == 200


def test_no_secret_means_no_check(client: TestClient) -> None:
    assert client.get(f"{BASE}/health").status_code == 200
    assert client.get(f"{BASE}/auth/me").status_code == 401


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        return None


async def test_resend_posts_the_email(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
        seen.append(request)
        return _Response(200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    sender = ResendEmailSender("IntelBook <no-reply@crest.test>", "re_test_key")
    await sender.send(EmailMessage(to="new.user@crest.test", subject="Hi", text="Open the link"))
    [request] = seen
    assert request.full_url == "https://api.resend.com/emails"
    assert request.get_header("Authorization") == "Bearer re_test_key"
    assert isinstance(request.data, bytes)
    body = json.loads(request.data)
    assert body == {
        "from": "IntelBook <no-reply@crest.test>",
        "to": ["new.user@crest.test"],
        "subject": "Hi",
        "text": "Open the link",
    }


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError("u", 422, "bad", Message(), io.BytesIO(b"")),
        urllib.error.URLError("down"),
        TimeoutError(),
        ConnectionResetError(),  # raised while reading the response, outside URLError
        http.client.RemoteDisconnected("closed"),
    ],
)
async def test_resend_failures_raise(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    sender = ResendEmailSender("IntelBook <no-reply@crest.test>", "re_test_key")
    with pytest.raises(EmailSendError):
        await sender.send(EmailMessage(to="a@crest.test", subject="s", text="t"))
