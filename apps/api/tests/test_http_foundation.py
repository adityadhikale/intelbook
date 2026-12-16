"""Envelope, error handling, request IDs, security headers, CORS, trusted hosts and docs."""

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, ValidationError

from app.api.deps import public
from app.core.config import Settings
from app.core.errors import AppError
from app.core.middleware import RequestContextMiddleware
from tests.conftest import make_settings

BASE = "/api/v1/intelbook"


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    email: str
    password: str


def add_test_routes(app: FastAPI) -> None:
    @app.post(f"{BASE}/_test/validate", dependencies=[public()])
    async def validate(body: LoginBody) -> dict[str, str]:
        return {"email": body.email}

    @app.get(f"{BASE}/_test/boom", dependencies=[public()])
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    @app.get(f"{BASE}/_test/conflict", dependencies=[public()])
    async def conflict() -> None:
        raise AppError(409, "Data changed since this review.", [{"code": "E-999"}])


def test_unknown_route_uses_envelope(client: TestClient) -> None:
    response = client.get(f"{BASE}/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {
        "isSuccess": False,
        "message": "Not Found",
        "data": None,
        "errors": [],
    }


def test_validation_error_does_not_echo_input(app: FastAPI, client: TestClient) -> None:
    add_test_routes(app)
    response = client.post(
        f"{BASE}/_test/validate",
        json={"email": "a@crest.test", "password": "hunter2-secret", "extra": "x"},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["isSuccess"] is False
    assert body["message"] == "The request is not valid."
    assert {e["field"] for e in body["errors"]} == {"extra"}
    assert "hunter2-secret" not in response.text


def test_app_error_keeps_status_and_codes(app: FastAPI, client: TestClient) -> None:
    add_test_routes(app)
    response = client.get(f"{BASE}/_test/conflict")
    assert response.status_code == 409
    assert response.json()["errors"] == [{"code": "E-999"}]


def test_unhandled_error_returns_envelope_without_details(app: FastAPI, client: TestClient) -> None:
    add_test_routes(app)
    response = client.get(f"{BASE}/_test/boom")
    assert response.status_code == 500
    assert response.json()["message"] == "Something went wrong. Please try again."
    assert "secret internal detail" not in response.text
    assert "X-Request-ID" in response.headers


def test_request_id_is_generated(client: TestClient) -> None:
    response = client.get(f"{BASE}/health")
    uuid.UUID(response.headers["X-Request-ID"])


def test_valid_request_id_is_echoed(client: TestClient) -> None:
    rid = "3f6c1d2e-aaaa-4bbb-8ccc-1234567890ab"
    response = client.get(f"{BASE}/health", headers={"X-Request-ID": rid})
    assert response.headers["X-Request-ID"] == rid


def test_unsafe_request_id_is_replaced(client: TestClient) -> None:
    response = client.get(f"{BASE}/health", headers={"X-Request-ID": "bad id\r\n<script>"})
    uuid.UUID(response.headers["X-Request-ID"])


def test_security_headers_on_api(client: TestClient) -> None:
    headers = client.get(f"{BASE}/health").headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in headers  # local / test only


def test_hsts_is_sent_when_enabled() -> None:
    inner = FastAPI()

    @inner.get("/x")
    async def x() -> dict[str, str]:
        return {}

    wrapped = RequestContextMiddleware(inner, hsts=True, docs_paths=frozenset())
    response = TestClient(wrapped).get("/x")
    assert response.headers["Strict-Transport-Security"].startswith("max-age=31536000")


def test_prod_settings_refuse_development_defaults(tmp_path: Path) -> None:
    db = {"database_url": "postgresql+asyncpg://ib_app:x@db.example/postgres"}
    with pytest.raises(ValidationError, match="IB_DATABASE_URL"):
        make_settings(tmp_path, environment="prod")
    with pytest.raises(ValidationError, match="IB_SIGNED_URL_SECRET"):
        make_settings(tmp_path, environment="prod", **db)
    keys = {
        "jwt_secret": "j" * 40,
        "field_encryption_key": "a2V5LWZvci10ZXN0cy1vbmx5LTAwMDAwMDAwMDAwMDA=",
        "pan_hash_key": "cGFuLWhhc2gta2V5LWZvci10ZXN0cy1vbmx5LTAwMDA=",
    }
    with pytest.raises(ValidationError, match="console email"):
        make_settings(tmp_path, environment="staging", signed_url_secret="x" * 40, **db, **keys)
    with pytest.raises(ValidationError, match="real hosts"):
        make_settings(tmp_path, environment="prod", allowed_hosts=["*"], **db)


def test_docs_are_off_in_prod(tmp_path: Path) -> None:
    values = make_settings(tmp_path).model_dump() | {"environment": "prod"}
    prod = Settings.model_construct(**values)
    assert prod.docs_enabled is False
    assert prod.is_production_like is True


def test_docs_available_outside_prod(client: TestClient) -> None:
    assert client.get(f"{BASE}/openapi.json").status_code == 200
    assert client.get(f"{BASE}/docs").status_code == 200


def test_cors_allows_only_the_web_origin(client: TestClient) -> None:
    allowed = client.options(
        f"{BASE}/health",
        headers={"Origin": "http://127.0.0.1:3000", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
    assert allowed.headers.get("access-control-allow-credentials") == "true"

    other = client.options(
        f"{BASE}/health",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in other.headers


def test_unknown_host_is_rejected(client: TestClient) -> None:
    response = client.get(f"{BASE}/health", headers={"Host": "evil.example"})
    assert response.status_code == 400


def test_openapi_documents_typed_envelopes(tmp_path: Path) -> None:
    from main import create_app

    schema = create_app(make_settings(tmp_path)).openapi()
    names = schema["components"]["schemas"]
    assert {"Envelope_MeOut_", "Envelope_SignInOut_", "AdminUserOut"} <= set(names)
    me = names["MeOut"]["properties"]
    assert {"fullName", "mfaEnabled", "permissions", "sessionId"} <= set(me)
