# ruff: noqa: F811
"""Admin settings, audit log search and export (PLAN.md M11, §17.2). Synthetic data only."""

from __future__ import annotations

import csv
import uuid
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.services import audit_search
from app.services.clients import IST
from tests.test_auth_flow import Seeded, _seed, bearer, login
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _new_client,
    _send,
    client,
    files,
    fresh_schema,
    owner,
    pytestmark,
    tokens,
    users,
)

SETTINGS = f"{BASE}/admin/settings"
AUDIT = f"{BASE}/admin/audit-log"


def _put(client: TestClient, tokens: Tokens, **values: Any) -> Any:
    return client.put(SETTINGS, json={"values": values}, headers=tokens["admin"])


def _audit(client: TestClient, tokens: Tokens, **params: Any) -> Any:
    return client.get(AUDIT, params=params, headers=tokens["admin"])


def _value(client: TestClient, tokens: Tokens, key: str) -> Any:
    rows = client.get(SETTINGS, headers=tokens["admin"]).json()["data"]
    return next(r for r in rows if r["key"] == key)


def test_only_an_admin_may_use_these_routes(client: TestClient, tokens: Tokens) -> None:
    for who in ("viewer", "analyst"):
        for url in (SETTINGS, AUDIT, f"{AUDIT}/options", f"{AUDIT}/export"):
            assert client.get(url, headers=tokens[who]).status_code == 403
        body = {"values": {"stale_account_days": 40}}
        assert client.put(SETTINGS, json=body, headers=tokens[who]).status_code == 403


def test_every_seeded_setting_is_listed_with_its_meaning(
    client: TestClient, tokens: Tokens
) -> None:
    rows = client.get(SETTINGS, headers=tokens["admin"]).json()["data"]
    assert len(rows) == 20
    assert {r["key"] for r in rows if r["editable"]} == {
        "qty_price_tolerance_pct", "pms_tieout_tolerance_pct", "pms_tieout_tolerance_abs_inr",
        "value_move_warning_pct", "account_move_warning_pct", "max_snapshot_age_days",
        "fuzzy_auto_threshold", "fuzzy_candidate_threshold", "stale_account_days",
        "stale_price_days", "upload_max_mb", "idle_timeout_minutes", "upload_review_expiry_days",
        "boundary_tolerance_days", "single_stock_limit_pct", "sector_limit_pct",
        "fund_house_limit_pct",
    }  # fmt: skip
    limits = {r["key"]: r["value"] for r in rows if r["key"].endswith("_limit_pct")}
    assert set(limits.values()) == {0}  # no limit until an Admin sets one
    for row in rows:
        assert row["value"] == row["default"], row["key"]
        assert row["editable"] == (row["note"] is None)
        if row["editable"]:
            assert row["min"] <= row["value"] <= row["max"]


def test_a_change_is_saved_audited_once_and_a_repeat_writes_nothing(
    client: TestClient, tokens: Tokens, users: dict[str, Seeded]
) -> None:
    r = _put(client, tokens, pms_tieout_tolerance_pct=0.75, value_move_warning_pct=20)
    assert r.status_code == 200, r.text
    row = _value(client, tokens, "pms_tieout_tolerance_pct")
    assert row["value"] == 0.75 and row["updatedByName"] and row["updatedAt"]
    assert _value(client, tokens, "value_move_warning_pct")["updatedAt"] is None  # not changed

    found = _audit(client, tokens, event_type="SETTINGS_CHANGE").json()
    assert found["meta"]["total"] == 1
    assert found["data"][0]["before"] == {"pms_tieout_tolerance_pct": 0.5}
    assert found["data"][0]["after"] == {"pms_tieout_tolerance_pct": 0.75}
    assert found["data"][0]["userId"] == str(users["admin"].id)

    r = _put(client, tokens, pms_tieout_tolerance_pct=0.75)
    assert r.json()["message"] == "Nothing to change."
    assert _audit(client, tokens, event_type="SETTINGS_CHANGE").json()["meta"]["total"] == 1


@pytest.mark.parametrize(
    "values",
    [
        {"no_such_setting": 1},
        {"upload_max_mb": 26},
        {"idle_timeout_minutes": 5},
        {"upload_review_expiry_days": 0},
        {"stale_account_days": 35.5},
        {"stale_account_days": 10**400},
        {"qty_price_tolerance_pct": -1},
        {"qty_price_tolerance_pct": 1.005},
        {"stale_account_days": True},
        {"stale_account_days": "40"},
        {"client_access_restriction_enabled": 1},  # nothing enforces it yet
        {"fuzzy_candidate_threshold": 95},  # above the one-click score of 90
        {"stale_account_days": 50, "upload_max_mb": 26},  # all or none
        {},
    ],
)
def test_bad_values_are_refused_and_nothing_is_saved(
    client: TestClient, tokens: Tokens, values: dict[str, Any]
) -> None:
    assert _put(client, tokens, **values).status_code == 422
    assert _value(client, tokens, "stale_account_days")["value"] == 35


def test_not_a_number_is_refused(client: TestClient, tokens: Tokens) -> None:
    r = client.put(
        SETTINGS,
        content='{"values": {"stale_account_days": NaN}}',
        headers={**tokens["admin"], "Content-Type": "application/json"},
    )
    assert r.status_code in (400, 422)


async def test_a_change_needs_recent_mfa(client: TestClient, owner: asyncpg.Connection) -> None:
    admin = await _seed("admin", mfa=True)
    headers = bearer(login(client, admin))
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = now() - interval '13 hours' WHERE user_id = $1",
        admin.id,
    )
    r = client.put(SETTINGS, json={"values": {"stale_account_days": 40}}, headers=headers)
    assert r.status_code == 403 and r.json()["errors"][0]["code"] == "MFA_REQUIRED"


async def test_the_upload_limit_and_the_idle_limit_follow_the_settings(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    assert _put(client, tokens, upload_max_mb=1, idle_timeout_minutes=60).status_code == 200
    try:
        r = _send(client, tokens, b"PK\x03\x04" + b"0" * (1024 * 1024))
        assert r.status_code == 413 and "max 1 MB" in r.json()["message"]
        me = client.get(f"{BASE}/auth/me", headers=tokens["viewer"]).json()["data"]
        assert me["idleTimeoutMinutes"] == 60
        for minutes, status in ((59, 200), (61, 401)):
            user = await _seed("viewer")
            login(client, user)
            await owner.execute(
                "UPDATE ib_sessions SET last_seen_at = now() - make_interval(mins => $2) "
                "WHERE user_id = $1", user.id, minutes,
            )  # fmt: skip
            assert client.post(f"{BASE}/auth/refresh").status_code == status
    finally:
        assert _put(client, tokens, upload_max_mb=25, idle_timeout_minutes=120).status_code == 200


def test_search_filters_by_client_record_user_and_day(
    client: TestClient, tokens: Tokens, users: dict[str, Seeded]
) -> None:
    cid, code = _new_client(client, tokens)
    found = _audit(client, tokens, client_code=f" {code.lower()} ").json()
    assert found["meta"]["total"] == 1
    row = found["data"][0]
    assert (row["eventType"], row["entityType"], row["clientCode"]) == ("CREATE", "client", code)
    assert row["userId"] == str(users["analyst"].id)
    assert _audit(client, tokens, entity_id=cid).json()["meta"]["total"] == 1
    assert _audit(client, tokens, client_code="CCL-999999").json()["meta"]["total"] == 0
    assert _audit(client, tokens, client_code="CCL\u2013000001").json()["meta"]["total"] == 0
    assert _audit(client, tokens, entity_id=str(uuid.uuid4())).json()["meta"]["total"] == 0

    today = datetime.now(UTC).astimezone(IST).date()
    same = {"entity_id": cid, "date_from": str(today), "date_to": str(today)}
    assert _audit(client, tokens, **same).json()["meta"]["total"] == 1
    old = str(today - timedelta(days=1))
    assert _audit(client, tokens, entity_id=cid, date_to=old).json()["meta"]["total"] == 0
    assert _audit(client, tokens, date_from=str(today), date_to=old).status_code == 422
    assert _audit(client, tokens, date_to="9999-12-31").status_code == 422
    assert _audit(client, tokens, event_type="a\x00b").status_code == 422
    assert _audit(client, tokens, client_code="\x00").status_code == 422

    first = _audit(client, tokens, page_size=2).json()["data"]
    second = _audit(client, tokens, page_size=2, page=2).json()["data"]
    ids = [r["id"] for r in first + second]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 4  # newest first

    options = client.get(f"{AUDIT}/options", headers=tokens["admin"]).json()["data"]
    assert "SETTINGS_CHANGE" in options["eventTypes"] and "client" in options["entityTypes"]


async def test_days_are_days_in_india(owner: asyncpg.Connection) -> None:
    where = audit_search.AuditFilter(
        date_from=datetime(2026, 3, 7).date(), date_to=datetime(2026, 3, 7).date()
    )
    low, high = (c.right.value for c in where.conditions())  # type: ignore[attr-defined]
    assert low.astimezone(UTC) == datetime(2026, 3, 6, 18, 30, tzinfo=UTC)
    assert high.astimezone(UTC) == datetime(2026, 3, 7, 18, 30, tzinfo=UTC)


def test_export_is_audited_complete_and_safe_to_open(
    client: TestClient, tokens: Tokens, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_search, "BATCH", 2)  # several batches
    evil = {**tokens["analyst"], "User-Agent": "=HYPERLINK(1)"}
    body = {
        "name": "Dummy Family", "clientType": "family",
        "businessLines": [{"businessLine": "pms", "category": "individual"}],
    }  # fmt: skip
    for _ in range(5):
        assert client.post(f"{BASE}/clients", json=body, headers=evil).status_code == 201
    params = {"entity_type": "client"}
    listed = _audit(client, tokens, **params, page_size=200).json()
    r = client.get(f"{AUDIT}/export", params=params, headers=tokens["admin"])
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(StringIO(r.content.decode("utf-8-sig"))))
    assert [int(x["Event ID"]) for x in rows] == [x["id"] for x in listed["data"]]
    assert rows[0]["Browser"] == "'=HYPERLINK(1)" and rows[0]["Time (IST)"].endswith("+05:30")

    logged = _audit(client, tokens, event_type="AUDIT_EXPORT").json()
    assert logged["meta"]["total"] == 1
    assert logged["data"][0]["after"] == {
        "filters": {"entity_type": "client"}, "rows": len(rows),
    }  # fmt: skip

    monkeypatch.setattr(audit_search, "MAX_EXPORT_ROWS", 2)
    r = client.get(f"{AUDIT}/export", params=params, headers=tokens["admin"])
    assert r.status_code == 400 and r.json()["errors"][0]["code"] == "EXPORT_TOO_LARGE"
    assert _audit(client, tokens, event_type="AUDIT_EXPORT").json()["meta"]["total"] == 1
