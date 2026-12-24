# ruff: noqa: F811
"""Every route against every lower role (PLAN.md §26.2, §26.5): a new route is covered the day
it is added. The role is checked before anything else, so the made-up ids never matter."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.route_guard import declared_routes
from tests.test_uploads import (  # noqa: F401  (fixtures)
    Tokens,
    client,
    files,
    fresh_schema,
    pytestmark,
    tokens,
    users,
)

REFUSED = {"analyst": ["viewer"], "admin": ["viewer", "analyst"]}


def _calls(client: TestClient) -> list[tuple[str, str, str]]:
    """(access, method, url) of every route that is not open."""
    app: Any = client.app
    found = []
    for methods, path, declared in declared_routes(app):
        (access,) = declared
        if access != "public":
            url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
            found += [(str(access), method, url) for method in methods]
    return found


def test_no_route_answers_without_a_token(client: TestClient) -> None:
    calls = _calls(client)
    assert len(calls) > 80
    for _, method, url in calls:
        assert client.request(method, url).status_code == 401, f"{method} {url}"


def test_no_route_answers_a_role_below_its_own(client: TestClient, tokens: Tokens) -> None:
    for access, method, url in _calls(client):
        for who in REFUSED.get(access, []):
            r = client.request(method, url, headers=tokens[who])
            assert r.status_code == 403, f"{who}: {method} {url} answered {r.status_code}"
            assert r.json()["errors"][0]["code"] == "FORBIDDEN"


def test_requests_are_limited_per_user_and_refused_ones_count(
    client: TestClient, tokens: Tokens, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_uploads import BASE

    app: Any = client.app
    limiter = app.state.rate_limits["user"]
    limiter._hits.clear()
    monkeypatch.setattr(limiter, "limit", 2)
    codes = [
        client.get(f"{BASE}{path}", headers=tokens["viewer"]).status_code
        for path in ("/admin/users", "/auth/me", "/auth/me")
    ]
    assert codes == [403, 200, 429]
    assert client.get(f"{BASE}/auth/me", headers=tokens["analyst"]).status_code == 200
