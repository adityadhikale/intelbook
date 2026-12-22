# ruff: noqa: F811
"""Editing, adding and removing one holding line in the portal (PLAN.md Journey 6). Each change
writes a new snapshot version. Synthetic data only."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _instrument,
    _new_client,
    _valid_isin,
    client,
    factory,
    files,
    fresh_schema,
    owner,
    pytestmark,
    tokens,
    users,
)

DAY = "2026-12-01"


def _account(client: TestClient, tokens: Tokens, cid: str, code: str = "ED-1") -> str:
    h = client.post(f"{BASE}/clients/{cid}/holders", headers=tokens["analyst"],
                    json={"holderCode": "ED-H", "name": "Edit Holder",
                          "holderType": "individual"})  # fmt: skip
    assert h.status_code == 201, h.text
    a = client.post(f"{BASE}/clients/{cid}/accounts", headers=tokens["analyst"],
                    json={"accountCode": code, "holderId": h.json()["data"]["id"],
                          "accountType": "demat", "provider": "Test Broker",
                          "isAdvised": True})  # fmt: skip
    assert a.status_code == 201, a.text
    return str(a.json()["data"]["id"])


def _stock(client: TestClient, tokens: Tokens, name: str) -> str:
    return str(_instrument(client, tokens, name=f"{name} {uuid.uuid4().hex[:6]} Ltd",
                           isin=_valid_isin(uuid.uuid4().hex[:8]))["id"])  # fmt: skip


async def _seed(owner: asyncpg.Connection, account_id: str, lines: list[tuple[str, ...]]) -> str:
    """A current snapshot v1 for DAY; a line is (instrument, qty, avg cost, invested, value)."""
    sid = str(uuid.uuid4())
    await owner.execute(
        "INSERT INTO ib_snapshots (id, account_id, as_of_date, version_num, status, source, "
        "committed_at, line_count) VALUES ($1::uuid, $2::uuid, $3::date, 1, 'current', 'template', "
        "now(), $4)",
        sid, account_id, __import__("datetime").date.fromisoformat(DAY), len(lines),
    )  # fmt: skip
    for ins, qty, avg, inv, val in lines:
        await owner.execute(
            "INSERT INTO ib_holding_lines (snapshot_id, instrument_id, quantity, avg_cost, "
            "currency, fx_rate, invested_native, market_value_native, invested_inr, "
            "market_value_inr, unrealised_pnl_inr, is_advised, source_sheet) VALUES "
            "($1::uuid, $2::uuid, $3::numeric, $4::numeric, 'INR', 1, $5::numeric, $6::numeric, "
            "$5::numeric, $6::numeric, $6::numeric - $5::numeric, true, 'Equity')",
            sid, ins, qty, avg, inv, val,
        )  # fmt: skip
    await owner.execute(
        "UPDATE ib_snapshots SET invested_inr = (SELECT sum(invested_inr) FROM ib_holding_lines "
        "WHERE snapshot_id = $1::uuid), market_value_inr = (SELECT sum(market_value_inr) FROM "
        "ib_holding_lines WHERE snapshot_id = $1::uuid) WHERE id = $1::uuid",
        sid,
    )
    return sid


def _lines(client: TestClient, tokens: Tokens, snapshot_id: str) -> dict[str, dict[str, Any]]:
    r = client.get(f"{BASE}/snapshots/{snapshot_id}", headers=tokens["viewer"])
    assert r.status_code == 200, r.text
    return {x["instrumentId"]: x for x in r.json()["data"]["lines"]}


def _timeline(client: TestClient, tokens: Tokens, account_id: str) -> list[dict[str, Any]]:
    r = client.get(f"{BASE}/accounts/{account_id}/snapshots", headers=tokens["viewer"])
    out: list[dict[str, Any]] = r.json()["data"]
    return out


async def test_a_line_is_edited_added_and_removed_as_new_versions(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession],
    owner: asyncpg.Connection,
) -> None:  # fmt: skip
    a, b, c = (_stock(client, tokens, n) for n in ("Alpha", "Beta", "Gamma"))
    cid, _ = _new_client(client, tokens)
    acct = _account(client, tokens, cid)
    s1 = await _seed(
        owner, acct, [(a, "10", "100", "1000", "1200"), (b, "5", "200", "1000", "800")]
    )
    line_a = _lines(client, tokens, s1)[a]["id"]
    an, vw = tokens["analyst"], tokens["viewer"]
    ver = client.get(f"{BASE}/clients/{cid}", headers=vw).json()["data"]["dataVersion"]

    # A Viewer cannot change anything; a reason is required.
    path = f"{BASE}/holding-lines/{line_a}"
    assert (
        client.patch(path, headers=vw, json={"quantity": "12", "reason": "Fix"}).status_code == 403
    )
    assert client.patch(path, headers=an, json={"quantity": "12"}).status_code == 422
    assert (
        client.patch(path, headers=an, json={"quantity": "12", "reason": "  "}).status_code == 422
    )
    assert client.patch(path, headers=an, json={"reason": "Nothing"}).status_code == 400
    assert (
        client.patch(path, headers=an, json={"quantity": "-1", "reason": "Negative"}).status_code
        == 400
    )
    assert (
        client.patch(path, headers=an, json={"marketValue": None, "reason": "Clear"}).status_code
        == 400
    )
    r = client.patch(path, headers=an, json={"fxRate": "83", "reason": "Rupee line"})
    assert r.status_code == 400  # an INR line has a rate of 1

    # Edit: quantity and value change; invested follows quantity x average cost.
    r = client.patch(path, headers=an, json={"quantity": "12", "marketValue": "1500",
                                             "reason": "Corrected after statement"})  # fmt: skip
    assert r.status_code == 200, r.text
    v2 = r.json()["data"]
    assert v2["versionNum"] == 2 and v2["status"] == "current" and v2["source"] == "portal"
    assert v2["supersedesId"] == s1 and v2["lineCount"] == 2
    assert v2["editReason"] == "Corrected after statement"
    assert v2["investedInr"] == "2200.0000" and v2["marketValueInr"] == "2300.0000"
    new_lines = _lines(client, tokens, v2["id"])
    edited = new_lines[a]
    assert edited["id"] == v2["lineId"] and edited["id"] != line_a
    assert (edited["quantity"], edited["investedInr"], edited["marketValueInr"]) == (
        "12.00000000", "1200.0000", "1500.0000",
    )  # fmt: skip
    assert edited["unrealisedPnlInr"] == "300.0000"
    assert new_lines[b]["marketValueInr"] == "800.0000"  # the other line is carried over
    tl = _timeline(client, tokens, acct)
    assert [(t["versionNum"], t["status"]) for t in tl] == [(2, "current"), (1, "superseded")]
    assert client.get(f"{BASE}/clients/{cid}", headers=vw).json()["data"]["dataVersion"] == ver + 1

    # The old line is not current any more: editing it again is refused, not applied twice.
    r = client.patch(path, headers=an, json={"quantity": "13", "reason": "Stale"})
    assert r.status_code == 409
    # Sending what it already holds writes no new version.
    r = client.patch(f"{BASE}/holding-lines/{edited['id']}", headers=an,
                     json={"quantity": "12", "reason": "Same"})  # fmt: skip
    assert r.status_code == 200 and r.json()["data"]["id"] == v2["id"]

    # Add a line for a third instrument; the same instrument twice is refused.
    add = f"{BASE}/accounts/{acct}/holding-lines"
    body = {"instrumentId": c, "quantity": "3", "avgCost": "50", "marketValue": "180",
            "reason": "Missing from the statement"}  # fmt: skip
    assert client.post(add, headers=vw, json=body).status_code == 403
    r = client.post(add, headers=an, json=body)
    assert r.status_code == 201, r.text
    v3 = r.json()["data"]
    assert v3["versionNum"] == 3 and v3["lineCount"] == 3 and v3["supersedesId"] == v2["id"]
    added = _lines(client, tokens, v3["id"])[c]
    assert added["id"] == v3["lineId"] and added["investedInr"] == "150.0000"
    assert added["isAdvised"] is True and added["currency"] == "INR"
    assert client.post(add, headers=an, json=body).status_code == 409
    assert client.post(add, headers=an, json={**body, "instrumentId": str(uuid.uuid4())}
                       ).status_code == 400  # fmt: skip
    assert client.post(add, headers=an, json={**body, "instrumentId": a, "currency": "USD"}
                       ).status_code in (400, 409)  # fmt: skip
    # A foreign amount needs a rate.
    d = _stock(client, tokens, "Delta")
    foreign = {**body, "instrumentId": d, "currency": "USD"}
    assert client.post(add, headers=an, json=foreign).status_code == 400
    r = client.post(add, headers=an, json={**foreign, "fxRate": "83.5", "marketValue": "10"})
    assert r.status_code == 201, r.text
    usd = _lines(client, tokens, r.json()["data"]["id"])[d]
    assert usd["marketValueInr"] == "835.0000" and usd["marketValueNative"] == "10.0000"
    assert usd["fxRate"] == "83.500000" and usd["investedInr"] == "12525.0000"

    # Remove a line: a new version without it; the last line can go too.
    cur = _timeline(client, tokens, acct)[0]
    line_b = _lines(client, tokens, cur["id"])[b]["id"]
    assert client.request("DELETE", f"{BASE}/holding-lines/{line_b}", headers=vw,
                          json={"reason": "Sold"}).status_code == 403  # fmt: skip
    r = client.request(
        "DELETE", f"{BASE}/holding-lines/{line_b}", headers=an, json={"reason": "Sold"}
    )
    assert r.status_code == 200, r.text
    v5 = r.json()["data"]
    assert v5["lineCount"] == 3 and v5["lineId"] is None
    assert b not in _lines(client, tokens, v5["id"])
    assert client.request("DELETE", path, headers=an, json={"reason": "Gone"}).status_code == 409

    # Every change is audited once, with the reason, the line before and after, and no notes.
    async with factory() as db:
        rows = (
            await db.execute(
                text("SELECT event_type, reason, before_state::text, after_state::text "
                     "FROM ib_audit_log WHERE client_id = :c AND entity_type = 'snapshot' "
                     "ORDER BY id"),
                {"c": cid},
            )
        ).all()  # fmt: skip
    assert [r[0] for r in rows] == ["SNAPSHOT_EDIT"] * 4
    assert [r[1] for r in rows][:3] == [
        "Corrected after statement", "Missing from the statement", "Missing from the statement",
    ]  # fmt: skip
    assert '"action": "edit"' in rows[0][2] and '"quantity": "10.00000000"' in rows[0][2]
    assert '"quantity": "12"' in rows[0][3]
    assert '"action": "remove"' in rows[3][2]


async def test_the_last_line_can_go_and_a_new_date_starts_at_version_one(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    a = _stock(client, tokens, "Alpha")
    cid, _ = _new_client(client, tokens)
    acct = _account(client, tokens, cid)
    an = tokens["analyst"]
    add = f"{BASE}/accounts/{acct}/holding-lines"
    body = {"instrumentId": a, "quantity": "1", "marketValue": "100", "reason": "First holding"}
    # No holdings and no date: the date is needed. A future date is refused.
    assert client.post(add, headers=an, json=body).status_code == 400
    assert client.post(add, headers=an, json={**body, "asOfDate": "2999-01-01"}).status_code == 400
    r = client.post(add, headers=an, json={**body, "asOfDate": DAY})
    assert r.status_code == 201, r.text
    v1 = r.json()["data"]
    assert (v1["versionNum"], v1["supersedesId"], v1["lineCount"]) == (1, None, 1)
    assert v1["investedInr"] is None  # no cost was given
    r = client.request("DELETE", f"{BASE}/holding-lines/{v1['lineId']}", headers=an,
                       json={"reason": "Entered by mistake"})  # fmt: skip
    assert r.status_code == 200, r.text
    empty = r.json()["data"]
    assert (empty["versionNum"], empty["lineCount"], empty["marketValueInr"]) == (2, 0, "0.0000")
    # Adding later goes to the latest current date.
    r = client.post(add, headers=an, json=body)
    assert r.status_code == 201 and r.json()["data"]["versionNum"] == 3
    assert client.patch(f"{BASE}/holding-lines/{uuid.uuid4()}", headers=an,
                        json={"quantity": "2", "reason": "Missing"}).status_code == 404  # fmt: skip


async def test_review_fixes_rates_limits_and_untouched_amounts(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    a, b = _stock(client, tokens, "Alpha"), _stock(client, tokens, "Beta")
    cid, _ = _new_client(client, tokens)
    acct = _account(client, tokens, cid)
    an = tokens["analyst"]
    # An older line: quantity 0 and an invested figure that is not quantity x cost.
    s1 = await _seed(owner, acct, [(a, "0", "100", "1000.00004", "1200"), (b, "5", "1", "5", "5")])
    line_a = _lines(client, tokens, s1)[a]["id"]
    r = client.patch(f"{BASE}/holding-lines/{line_a}", headers=an,
                     json={"isAdvised": False, "reason": "Make it memo"})  # fmt: skip
    assert r.status_code == 200, r.text  # the old quantity is not re-checked
    v2 = r.json()["data"]
    kept = _lines(client, tokens, v2["id"])[a]
    assert kept["isAdvised"] is False and kept["investedInr"] == "1000.0000"  # untouched amounts
    # Changing the quantity does check it.
    path = f"{BASE}/holding-lines/{kept['id']}"
    assert (
        client.patch(path, headers=an, json={"quantity": "-1", "reason": "Negative"}).status_code
        == 400
    )

    # A rate is kept to 6 places; one that rounds to zero is refused (not a server error).
    add = f"{BASE}/accounts/{acct}/holding-lines"
    c = _stock(client, tokens, "Gamma")
    body = {"instrumentId": c, "quantity": "1", "marketValue": "10", "currency": "USD",
            "reason": "Offshore"}  # fmt: skip
    assert client.post(add, headers=an, json={**body, "fxRate": "0.0000001"}).status_code == 400
    r = client.post(add, headers=an, json={**body, "fxRate": "83.1234567"})
    assert r.status_code == 201, r.text
    usd = _lines(client, tokens, r.json()["data"]["id"])[c]
    assert usd["fxRate"] == "83.123457" and usd["marketValueInr"] == "831.2346"

    # Rupee amounts too large for the column are a clear 400, not a server error.
    d = _stock(client, tokens, "Delta")
    big = {**body, "instrumentId": d, "marketValue": "5000000000000000", "fxRate": "100"}
    assert client.post(add, headers=an, json=big).status_code == 400
