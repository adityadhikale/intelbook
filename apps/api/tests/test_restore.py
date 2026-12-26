# ruff: noqa: F811
"""Deleted records and restore (PLAN.md M11, §17.2, §22.5). Synthetic data only."""

from __future__ import annotations

import json
import uuid
from datetime import date
from io import BytesIO
from typing import Any

import asyncpg
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.test_accounts import _account, _holder
from tests.test_auth_flow import _seed, bearer, login
from tests.test_products import _investment, _product
from tests.test_upload_apply import _bytes, _commit, _fill
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _download,
    _instrument,
    _new_client,
    client,
    factory,
    files,
    fresh_schema,
    owner,
    pytestmark,
    tokens,
    users,
)

WHY = {"reason": "Entered twice"}


def _delete(client: TestClient, tokens: Tokens, path: str) -> None:
    r = client.request("DELETE", f"{BASE}{path}", json=WHY, headers=tokens["admin"])
    assert r.status_code == 200, r.text


def _list(client: TestClient, tokens: Tokens, kind: str | None = None) -> list[dict[str, Any]]:
    params = {"page_size": 200, **({"entity_type": kind} if kind else {})}
    r = client.get(f"{BASE}/admin/deleted", params=params, headers=tokens["admin"])
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()["data"]
    assert r.json()["meta"]["total"] == len(rows)
    return rows


def _find(client: TestClient, tokens: Tokens, kind: str, item_id: str) -> dict[str, Any] | None:
    return next((r for r in _list(client, tokens, kind) if r["id"] == item_id), None)


def _restore(
    client: TestClient, tokens: Tokens, kind: str, item_id: str, code: str | None = None
) -> str:
    """Restore, or with `code` expect a refusal with that code. Returns the message."""
    body = {"entityType": kind, "id": item_id, "reason": "Deleted by mistake"}
    r = client.post(f"{BASE}/admin/restore", json=body, headers=tokens["admin"])
    if code is None:
        assert r.status_code == 200, r.text
        assert _find(client, tokens, kind, item_id) is None
    else:
        assert r.status_code == 409, r.text
        assert r.json()["errors"][0]["code"] == code
    return str(r.json()["message"])


def _get(client: TestClient, tokens: Tokens, path: str, expect: int = 200) -> Any:
    r = client.get(f"{BASE}{path}", headers=tokens["admin"])
    assert r.status_code == expect, r.text
    return r.json()["data"]


def _post(client: TestClient, tokens: Tokens, path: str, **body: Any) -> dict[str, Any]:
    r = client.post(f"{BASE}{path}", json=body, headers=tokens["admin"])
    assert r.status_code in (200, 201), r.text
    made: dict[str, Any] = r.json()["data"]
    return made


async def test_access_reason_and_recent_mfa(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    cid, _ = _new_client(client, tokens)
    _delete(client, tokens, f"/clients/{cid}")
    body = {"entityType": "client", "id": cid, "reason": "Deleted by mistake"}
    url = f"{BASE}/admin/restore"
    for who in ("viewer", "analyst"):
        assert client.get(f"{BASE}/admin/deleted", headers=tokens[who]).status_code == 403
        assert client.post(url, json=body, headers=tokens[who]).status_code == 403
    bad: list[dict[str, Any]] = [
        {"reason": "  a  "}, {"reason": "a\x00bcd"}, {"entityType": "user"}, {"id": "1"},
    ]  # fmt: skip
    for change in bad:
        r = client.post(url, json={**body, **change}, headers=tokens["admin"])
        assert r.status_code == 422, change
    gone = {**body, "id": str(uuid.uuid4())}
    assert client.post(url, json=gone, headers=tokens["admin"]).status_code == 404

    admin = await _seed("admin", mfa=True)
    headers = bearer(login(client, admin))
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = now() - interval '13 hours' WHERE user_id = $1",
        admin.id,
    )
    r = client.post(url, json=body, headers=headers)
    assert r.status_code == 403 and r.json()["errors"][0]["code"] == "MFA_REQUIRED"


async def test_a_client_comes_back_whole_and_audited(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    cid, code = _new_client(client, tokens)
    hid = _holder(client, tokens["analyst"], cid)
    aid = _account(client, tokens["analyst"], cid, hid)["data"]["id"]
    version = _get(client, tokens, f"/clients/{cid}")["dataVersion"]
    _delete(client, tokens, f"/clients/{cid}")
    _get(client, tokens, f"/clients/{cid}", 404)

    row = _find(client, tokens, "client", cid)
    assert row is not None
    assert (row["label"], row["clientCode"], row["clientDeleted"]) == ("Dummy Family", code, True)
    assert row["deletedReason"] == WHY["reason"] and row["deletedByName"] and row["deletedAt"]
    assert row in _list(client, tokens)  # and in the list of every kind

    assert _restore(client, tokens, "client", cid) == "Client restored."
    back = _get(client, tokens, f"/clients/{cid}")
    assert back["clientCode"] == code and back["dataVersion"] == version + 2
    assert [x["businessLine"] for x in back["businessLines"]] == ["pms"]
    assert _get(client, tokens, f"/accounts/{aid}")["holderId"] == hid
    _restore(client, tokens, "client", cid, "NOT_DELETED")

    audit = await owner.fetch(
        "SELECT * FROM ib_audit_log WHERE entity_id = $1 AND event_type = 'RESTORE'",
        uuid.UUID(cid),
    )
    assert len(audit) == 1 and audit[0]["reason"] == "Deleted by mistake"
    assert str(audit[0]["client_id"]) == cid
    assert json.loads(audit[0]["before_state"])["deleted_reason"] == WHY["reason"]


def test_parents_come_back_first(client: TestClient, tokens: Tokens) -> None:
    product = _product(client, tokens)["data"]
    cid, _ = _new_client(client, tokens)
    hid = _holder(client, tokens["analyst"], cid)
    made = _account(client, tokens["analyst"], cid, hid, accountType="pms", productId=product["id"])
    aid = made["data"]["id"]
    inv = _investment(client, tokens, aid, product["id"])["data"]["id"]
    for path in (
        f"/investments/{inv}", f"/accounts/{aid}", f"/holders/{hid}",
        f"/products/{product['id']}", f"/clients/{cid}",
    ):  # fmt: skip
        _delete(client, tokens, path)

    row = _find(client, tokens, "client_investment", inv)
    assert row is not None
    assert row["label"] == f"{product['name']} in RISHI-DMT-ZER from 01-Apr-2025"
    assert row["clientId"] == cid and row["clientDeleted"] is True

    assert "Dummy Family" in _restore(client, tokens, "account", aid, "PARENT_DELETED")
    _restore(client, tokens, "client", cid)
    assert "RISHI-DMT-ZER" in _restore(client, tokens, "client_investment", inv, "PARENT_DELETED")
    assert "Holder RISHI" in _restore(client, tokens, "account", aid, "PARENT_DELETED")
    _restore(client, tokens, "holder", hid)
    assert product["name"] in _restore(client, tokens, "account", aid, "PARENT_DELETED")
    _restore(client, tokens, "product", product["id"])
    _restore(client, tokens, "account", aid)
    _restore(client, tokens, "client_investment", inv)
    assert [x["id"] for x in _get(client, tokens, f"/accounts/{aid}/investments")] == [inv]


def test_a_live_record_is_never_displaced(client: TestClient, tokens: Tokens) -> None:
    cid, _ = _new_client(client, tokens)
    pan = {"name": "Dummy", "holderType": "individual", "pan": "ABCPE1234F"}
    old = _post(client, tokens, f"/clients/{cid}/holders", holderCode="OLD", **pan)["id"]
    _delete(client, tokens, f"/holders/{old}")
    row = _find(client, tokens, "holder", old)
    assert row is not None and row["label"] == "Dummy (OLD)"
    assert "ABCPE1234F" not in json.dumps(row)
    new = _post(client, tokens, f"/clients/{cid}/holders", holderCode="NEW", **pan)["id"]
    message = _restore(client, tokens, "holder", old, "TAKEN")
    assert "same PAN" in message and "ABCPE" not in message
    _delete(client, tokens, f"/holders/{new}")
    _restore(client, tokens, "holder", old)

    product = _product(client, tokens)["data"]
    _delete(client, tokens, f"/products/{product['id']}")
    _product(client, tokens, name=product["name"].upper())  # differs in capitals only
    _restore(client, tokens, "product", product["id"], "TAKEN")

    lines = [{"businessLine": "pms", "category": "individual"}]
    both = [*lines, {"businessLine": "outer_pms"}]
    for wanted in (both, lines, both):
        r = client.put(
            f"{BASE}/clients/{cid}", json={"businessLines": wanted}, headers=tokens["admin"]
        )
        assert r.status_code == 200, r.text
    row = next(r for r in _list(client, tokens, "client_business_line") if r["clientId"] == cid)
    assert row["label"] == "OUTER PMS"
    _restore(client, tokens, "client_business_line", row["id"], "TAKEN")


async def test_advisory_records(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    cid, _ = _new_client(client, tokens)
    base = f"/clients/{cid}"
    note = _post(client, tokens, f"{base}/review-notes", theme="Theme")["id"]
    act = _post(client, tokens, f"{base}/action-items", title="Do it", reviewNoteId=note)["id"]
    ask = _post(client, tokens, f"{base}/data-requests", item="Form 16")["id"]
    rec = _post(
        client, tokens, f"{base}/reconciliation-notes", topic="Secret topic", note="Private"
    )["id"]
    # The action goes first, so it still points at the note that goes after it.
    _delete(client, tokens, f"{base}/action-items/{act}")
    _delete(client, tokens, f"{base}/review-notes/{note}")
    _delete(client, tokens, f"{base}/data-requests/{ask}")
    _delete(client, tokens, f"{base}/reconciliation-notes/{rec}")

    before = _get(client, tokens, base)["dataVersion"]
    _restore(client, tokens, "action_item", act)
    items = _get(client, tokens, f"{base}/action-items")
    assert [(x["id"], x["reviewNoteId"]) for x in items] == [(act, None)]  # its note is gone
    assert _get(client, tokens, base)["dataVersion"] == before + 1
    _restore(client, tokens, "review_note", note)
    _restore(client, tokens, "data_request", ask)
    _restore(client, tokens, "reconciliation_note", rec)
    assert [x["id"] for x in _get(client, tokens, f"{base}/reconciliation-notes")] == [rec]
    audit = await owner.fetch(
        "SELECT before_state::text || after_state::text AS both FROM ib_audit_log "
        "WHERE entity_id = $1 AND event_type = 'RESTORE'", uuid.UUID(rec),
    )  # fmt: skip
    assert len(audit) == 1 and "Secret" not in audit[0]["both"]  # internal: never copied


async def test_plans_and_views(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    cid, _ = _new_client(client, tokens)
    plans = f"/clients/{cid}/allocation-plans"
    lines = [{"assetClass": "equity", "targetPct": "60"}, {"assetClass": "bond", "targetPct": "40"}]
    plan = _post(client, tokens, plans, planName="FY27", planDate="2026-12-01", lines=lines)["id"]
    # A line removed earlier, by itself, does not come back with the plan.
    await owner.execute(
        "UPDATE ib_allocation_plan_lines SET is_deleted = true, deleted_at = now() "
        "WHERE plan_id = $1 AND asset_class = 'bond'", uuid.UUID(plan),
    )  # fmt: skip
    _delete(client, tokens, f"{plans}/{plan}")
    row = _find(client, tokens, "allocation_plan", plan)
    assert row is not None and row["label"] == "FY27, 01-Dec-2026 (version 1)"
    other = _post(client, tokens, plans, planName="fy27", planDate="2026-12-01", lines=lines)["id"]
    _restore(client, tokens, "allocation_plan", plan, "TAKEN")
    _delete(client, tokens, f"{plans}/{other}")
    _restore(client, tokens, "allocation_plan", plan)
    back = _get(client, tokens, f"{plans}/{plan}")
    assert [x["assetClass"] for x in back["lines"]] == ["equity"]

    stock = _instrument(client, tokens, name=f"Restore {uuid.uuid4().hex[:6]} Ltd")
    views = f"/clients/{cid}/client-views"
    old = _post(client, tokens, views, instrumentId=stock["id"], view="hold")["id"]
    _delete(client, tokens, f"{views}/{old}")
    new = _post(client, tokens, views, instrumentId=stock["id"], view="sell")["id"]
    _restore(client, tokens, "client_view", old, "TAKEN")
    _delete(client, tokens, f"{views}/{new}")
    _restore(client, tokens, "client_view", old)
    assert [x["id"] for x in _get(client, tokens, views)] == [old]


def test_aliases(client: TestClient, tokens: Tokens) -> None:
    tag = uuid.uuid4().hex[:6]
    a = _instrument(client, tokens, name=f"Alias One {tag} Ltd")["id"]
    b = _instrument(client, tokens, name=f"Alias Two {tag} Ltd")["id"]
    alias = {"alias": f"Nick {tag}", "aliasType": "name"}
    ids = []
    for _ in range(2):
        made = _post(client, tokens, f"/instruments/{a}/aliases", **alias)
        ids.append(made["id"])
        _delete(client, tokens, f"/instruments/{a}/aliases/{made['id']}")
    _restore(client, tokens, "instrument_alias", ids[0])
    _restore(client, tokens, "instrument_alias", ids[1], "TAKEN")
    merge = {"targetId": b, "reason": "Same company"}
    r = client.post(f"{BASE}/instruments/{a}/merge", json=merge, headers=tokens["admin"])
    assert r.status_code == 200, r.text
    # Its instrument is gone for good: not offered, and refused if asked for.
    assert _find(client, tokens, "instrument_alias", ids[1]) is None
    _restore(client, tokens, "instrument_alias", ids[1], "MERGED")


async def test_an_account_with_holdings_cannot_be_deleted(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    stock = _instrument(client, tokens, name=f"Held {uuid.uuid4().hex[:6]} Ltd")
    cid, _ = _new_client(client, tokens)
    hid = _holder(client, tokens["analyst"], cid)
    aid = _account(client, tokens["analyst"], cid, hid)["data"]["id"]
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Equity", 2, {
        "Account Code": "RISHI-DMT-ZER", "As-of Date": date(2026, 12, 1),
        "Instrument Name": stock["name"], "Listed (Y/N)": "Y", "Quantity": 10,
        "Avg Cost (₹)": 100, "Invested (₹)": 1000, "Current Value (₹)": 1200,
        "Advised (Y/N)": "Y",
    })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    r = client.request("DELETE", f"{BASE}/accounts/{aid}", json=WHY, headers=tokens["admin"])
    assert r.status_code == 409 and r.json()["errors"][0]["code"] == "HAS_HOLDINGS"
    assert "Close it instead" in r.json()["message"]
    # Removing its last line leaves an empty current version, and then it can go.
    versions = _get(client, tokens, f"/accounts/{aid}/snapshots")
    held = _get(client, tokens, f"/snapshots/{versions[0]['id']}")["lines"][0]["id"]
    _delete(client, tokens, f"/holding-lines/{held}")
    _delete(client, tokens, f"/accounts/{aid}")
