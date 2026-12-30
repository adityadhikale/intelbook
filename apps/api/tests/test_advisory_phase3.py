# ruff: noqa: F811
"""The advisory portal (PLAN.md Phase 3): firm views, boards with history, one active plan per
name, plan against actual, and concentration across clients. Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.portfolio import today_ist
from tests.test_upload_apply import _bytes, _commit, _fill
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _download,
    _instrument,
    _new_client,
    _valid_isin,
    client,
    factory,
    files,
    fresh_schema,
    pytestmark,
    tokens,
    users,
)

WHY = "Because of the test"


def _call(
    client: TestClient, tokens: Tokens, method: str, path: str, who: str = "analyst",
    code: int | None = None, **body: Any,
) -> Any:  # fmt: skip
    r = client.request(method, f"{BASE}{path}", headers=tokens[who], json=body or None)
    if code is not None:
        assert r.status_code == code, f"{method} {path}: {r.status_code} {r.text}"
        return r.json()
    assert r.status_code < 300, f"{method} {path}: {r.status_code} {r.text}"
    return r.json()["data"]


def _stock(client: TestClient, tokens: Tokens, name: str, **more: Any) -> dict[str, Any]:
    return _instrument(client, tokens, name=f"{name} {uuid.uuid4().hex[:6]} Ltd",
                       isin=_valid_isin(uuid.uuid4().hex[:8]), **more)  # fmt: skip


async def _hold(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,
    accounts: dict[str, dict[str, Any]], lines: list[tuple[str, date, Any, int, int, str]],
) -> str:  # fmt: skip
    """A client with these accounts and Equity lines (account, day, instrument, cost, value,
    advised)."""
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {"Holder Code": "H-1", "Holder Name": "Test Holder",
                             "Holder Type": "individual"})  # fmt: skip
    for row, (code, more) in enumerate(accounts.items(), 2):
        _fill(wb, "Accounts", row, {
            "Account Code": code, "Holder Code": "H-1", "Account Type": "demat",
            "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": "Y",
            "Status": "active", "Sleeve": "Core", **more,
        })  # fmt: skip
    for row, (code, day, ins, cost, value, advised) in enumerate(lines, 2):
        _fill(wb, "Equity", row, {
            "Account Code": code, "As-of Date": day, "Instrument Name": ins["name"],
            "ISIN": ins["isin"], "Listed (Y/N)": "Y", "Quantity": 10, "Invested (₹)": cost,
            "Current Value (₹)": value, "Advised (Y/N)": advised,
        })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    return cid


async def test_firm_views_are_kept_with_history_and_follow_a_merge(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    a, b = _stock(client, tokens, "Alpha"), _stock(client, tokens, "Beta")
    today = today_ist()
    body = {"instrumentId": a["id"], "view": "buy", "conviction": "high", "targetPrice": "120.5",
            "rationale": "SECRET-WHY", "tags": [" Quality ", "quality", "Banks"]}  # fmt: skip
    _call(client, tokens, "POST", "/views/firm", "viewer", 403, **body)
    for bad in ({"targetPrice": "0"}, {"view": "maybe"}, {"conviction": "huge"}):
        _call(client, tokens, "POST", "/views/firm", code=422, **{**body, **bad})
    later = (today + timedelta(days=1)).isoformat()
    _call(client, tokens, "POST", "/views/firm", code=400, **body, effectiveFrom=later)
    _call(client, tokens, "POST", "/views/firm", code=400, **body, effectiveFrom="2026-12-01",
          expiresOn="2026-11-30")  # fmt: skip
    made = _call(client, tokens, "POST", "/views/firm", **body, effectiveFrom="2026-12-01")
    assert made["tags"] == ["Quality", "Banks"] and made["targetPrice"] == "120.5000"
    assert made["isCurrent"] and not made["isExpired"] and made["latestPrice"] is None
    _call(client, tokens, "POST", "/views/firm", code=409, **body)  # replace it instead

    closes = [("2026-12-10", "nse", 100), ("2026-12-11", "bse", 104), ("2026-12-11", "nse", 105),
              ("2026-12-12", "amfi", 1)]  # fmt: skip
    async with factory() as db:
        for day, source, close in closes:
            await db.execute(
                text("INSERT INTO ib_prices (instrument_id, price_date, source, close) "
                     "VALUES (:i, :d, :s, :c)"),
                {"i": a["id"], "d": date.fromisoformat(day), "s": source, "c": close},
            )  # fmt: skip
        await db.commit()

    path = f"/views/firm/{made['id']}"
    _call(client, tokens, "PUT", path, code=422, view="sell")  # a reason is needed
    _call(client, tokens, "PUT", path, code=400, view=None, reason=WHY)
    same = _call(client, tokens, "PUT", path, view="buy", tags=["Quality", "Banks"], reason=WHY)
    assert same["id"] == made["id"]  # nothing changed: no new row
    new = _call(client, tokens, "PUT", path, view="reduce", conviction=None, reason=WHY)
    assert (new["view"], new["conviction"], new["targetPrice"]) == ("reduce", None, "120.5000")
    assert (new["latestPrice"], new["latestPriceDate"]) == ("105.00000000", "2026-12-11")
    assert new["rationale"] == "SECRET-WHY" and new["effectiveFrom"] == today.isoformat()
    _call(client, tokens, "PUT", path, code=409, view="sell", reason=WHY)  # already replaced
    _call(client, tokens, "DELETE", path, code=409, reason=WHY)

    only = f"/views/firm?instrumentId={a['id']}"
    assert [v["id"] for v in _call(client, tokens, "GET", only, "viewer")] == [new["id"]]
    every = _call(client, tokens, "GET", f"{only}&includeHistory=true", "viewer")
    assert [(v["id"], v["isCurrent"]) for v in every] == [(new["id"], True), (made["id"], False)]
    assert every[1]["supersededBy"] == new["id"]

    # A merge: B keeps its own current view, and A's is archived with its history on B.
    kept = _call(client, tokens, "POST", "/views/firm", instrumentId=b["id"], view="hold")
    assert kept["latestPrice"] is None
    _call(client, tokens, "POST", f"/instruments/{a['id']}/merge", "admin", targetId=b["id"],
          reason="Same company")  # fmt: skip
    every = _call(client, tokens, "GET", f"/views/firm?includeHistory=true&instrumentId={b['id']}")
    assert {v["id"]: v["isCurrent"] for v in every} == {
        kept["id"]: True, new["id"]: False, made["id"]: False,
    }  # fmt: skip
    # A's prices are B's now, until B has newer ones of its own.
    assert {v["latestPrice"] for v in every} == {"105.00000000"}
    _call(client, tokens, "POST", "/views/firm", code=400, instrumentId=a["id"], view="buy")

    # Removed, and brought back while nothing has taken its place.
    _call(client, tokens, "DELETE", f"/views/firm/{kept['id']}", reason=WHY)
    row = next(r for r in _call(client, tokens, "GET", "/admin/deleted?entity_type=firm_view",
                                "admin") if r["id"] == kept["id"])  # fmt: skip
    assert row["label"] == f"{b['name']}: hold" and row["clientId"] is None
    other = _call(client, tokens, "POST", "/views/firm", instrumentId=b["id"], view="sell")
    back = {"entityType": "firm_view", "id": kept["id"], "reason": WHY}
    _call(client, tokens, "POST", "/admin/restore", "admin", 409, **back)
    _call(client, tokens, "DELETE", f"/views/firm/{other['id']}", reason=WHY)
    _call(client, tokens, "POST", "/admin/restore", "admin", **back)

    async with factory() as db:
        rows = await db.execute(
            text("SELECT event_type, before_state::text || coalesce(after_state::text, '') AS t, "
                 "after_state::text AS a FROM ib_audit_log WHERE entity_type = 'firm_view'")
        )  # fmt: skip
        trail = rows.all()
    assert {r.event_type for r in trail} == {"CREATE", "UPDATE", "DELETE", "RESTORE"}
    assert "SECRET-WHY" not in str(trail)


async def test_the_client_view_wins_over_the_firm_view(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    a, b, c, d = (_stock(client, tokens, n) for n in ("Aa", "Bb", "Cc", "Dd"))
    e = _stock(client, tokens, "Ee")
    day = date(2026, 12, 1)
    cid = await _hold(client, tokens, factory, files, {"ACC-1": {}},
                      [("ACC-1", day, x, 100, 200, "Y") for x in (a, b, c, d)])  # fmt: skip
    for ins, more in ((a, {}), (b, {}), (e, {}),
                      (c, {"effectiveFrom": "2026-12-01", "expiresOn": "2026-12-02"})):  # fmt: skip
        _call(client, tokens, "POST", "/views/firm", instrumentId=ins["id"], view="buy", **more)
    _call(client, tokens, "POST", f"/clients/{cid}/client-views", instrumentId=b["id"],
          view="sell")  # fmt: skip
    rows = {r["instrumentId"]: r
            for r in _call(client, tokens, "GET", f"/clients/{cid}/views", "viewer")}  # fmt: skip
    assert set(rows) == {x["id"] for x in (a, b, c, d)}  # E is not held
    seen = {k: (r["view"], r["source"], r["differs"], r["firmViewExpired"])
            for k, r in rows.items()}  # fmt: skip
    assert seen[a["id"]] == ("buy", "firm", False, False)
    assert seen[b["id"]] == ("sell", "client", True, False)
    assert seen[c["id"]] == (None, None, False, True)
    assert seen[d["id"]] == (None, None, False, False)
    assert rows[a["id"]]["heldValue"] == "200.0000"
    _call(client, tokens, "GET", f"/clients/{uuid.uuid4()}/views", "viewer", 404)


async def test_the_boards_list_every_client_and_say_who_moved_what(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    (one, code), (two, _) = _new_client(client, tokens), _new_client(client, tokens)
    late = _call(client, tokens, "POST", f"/clients/{one}/action-items", title="Late one",
                 dueDate="2026-01-05", ownerText="The accountant")  # fmt: skip
    old = _call(client, tokens, "POST", f"/clients/{two}/action-items", title="Done long ago",
                status="done")  # fmt: skip
    new = _call(client, tokens, "POST", f"/clients/{two}/action-items", title="Done now",
                status="done")  # fmt: skip
    ask = _call(client, tokens, "POST", f"/clients/{one}/data-requests", item="Bank statement")
    async with factory() as db:
        await db.execute(
            text("UPDATE ib_action_items SET completed_at = now() - interval '31 days' "
                 "WHERE id = :i"), {"i": old["id"]},
        )  # fmt: skip
        await db.commit()

    def board() -> dict[str, Any]:
        rows = _call(client, tokens, "GET", "/firm/action-items", "viewer")
        return {r["id"]: r for r in rows}

    found = board()
    assert found[late["id"]]["overdue"] and found[late["id"]]["clientCode"] == code
    assert found[late["id"]]["ownerName"] == "The accountant"
    assert old["id"] not in found and not found[new["id"]]["overdue"]
    asked = _call(client, tokens, "GET", "/firm/data-requests", "viewer")
    assert next(r for r in asked if r["id"] == ask["id"])["status"] == "open"

    path = f"/clients/{one}/action-items/{late['id']}"
    _call(client, tokens, "PUT", path, status="in_progress", reason="Started today")
    _call(client, tokens, "PUT", path, title="Late one, renamed", reason="Wording")
    _call(client, tokens, "PUT", path, status="done", reason="Finished")
    history = _call(client, tokens, "GET", f"{path}/history")
    assert [(h["event"], h["fromStatus"], h["toStatus"], h["reason"]) for h in history] == [
        ("update", "in_progress", "done", "Finished"),
        ("update", "not_started", "in_progress", "Started today"),
        ("create", None, "not_started", None),
    ]
    assert all(h["byName"] and not h["fromUpload"] for h in history)
    seen = _call(client, tokens, "GET", f"{path}/history", "viewer")
    assert [h["reason"] for h in seen] == [None, None, None] and seen[0]["toStatus"] == "done"
    _call(client, tokens, "GET", f"/clients/{two}/action-items/{late['id']}/history", "viewer",
          404)  # fmt: skip
    assert _call(client, tokens, "GET", f"/clients/{one}/data-requests/{ask['id']}/history")
    # A deleted client's records leave the boards.
    async with factory() as db:
        await db.execute(text("UPDATE ib_clients SET is_deleted = true WHERE id = :i"), {"i": one})
        await db.commit()
    assert late["id"] not in board()


async def test_one_plan_of_a_name_is_active_and_it_is_the_newest(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    plans = f"/clients/{cid}/allocation-plans"
    lines = [{"assetClass": "equity", "targetPct": "60", "lineType": "new_money"}]

    def states() -> dict[str, str]:
        rows = _call(client, tokens, "GET", f"{plans}?includeSuperseded=true")
        return {r["id"]: r["status"] for r in rows}

    def make(name: str, day: str, status: str = "active") -> Any:
        return client.post(f"{BASE}{plans}", headers=tokens["analyst"],
                           json={"planName": name, "planDate": day, "lines": lines,
                                 "status": status})  # fmt: skip

    jan = make("FY27", "2026-01-01").json()["data"]["id"]
    other = make("Other", "2026-01-01").json()["data"]["id"]
    draft = make(" fy27 ", "2026-03-01", "draft").json()["data"]["id"]
    assert states() == {jan: "active", other: "active", draft: "draft"}  # a draft replaces nothing
    r = client.put(f"{BASE}{plans}/{draft}", headers=tokens["analyst"],
                   json={"status": "active", "reason": WHY})  # fmt: skip
    assert r.status_code == 200, r.text
    assert states() == {jan: "superseded", other: "active", draft: "active"}
    r = make("FY27", "2026-02-01")
    assert r.status_code == 409 and "01-Mar-2026" in r.json()["message"]
    older = make("FY27", "2026-02-01", "draft").json()["data"]["id"]
    r = client.put(f"{BASE}{plans}/{older}", headers=tokens["analyst"],
                   json={"status": "active", "reason": WHY})  # fmt: skip
    assert r.status_code == 409

    # The status of a line is in the history, over every version of the name.
    moved = [{**lines[0], "status": "in_progress"}]
    r = client.put(f"{BASE}{plans}/{draft}", headers=tokens["analyst"],
                   json={"lines": moved, "reason": "Started"})  # fmt: skip
    current = r.json()["data"]["id"]
    history = _call(client, tokens, "GET", f"{plans}/{current}/history")
    assert history[0]["lines"] == [{"target": "equity", "from": "planned", "to": "in_progress"}]
    assert any(h["fromStatus"] == "active" and h["toStatus"] == "superseded"
               and h["planDate"] == "2026-01-01" for h in history)  # fmt: skip

    # Restoring an active plan while another of its name is active is refused.
    client.request("DELETE", f"{BASE}{plans}/{current}", headers=tokens["analyst"],
                   json={"reason": WHY})  # fmt: skip
    newer = make("FY27", "2026-04-01").json()["data"]["id"]
    back = {"entityType": "allocation_plan", "id": current, "reason": WHY}
    _call(client, tokens, "POST", "/admin/restore", "admin", 409, **back)

    # An upload: a newer date replaces the active plan, an older one in the same file does not.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Allocation Plan"]
    for row in range(2, ws.max_row + 1):
        for col in range(1, ws.max_column + 1):
            ws.cell(row, col).value = None
    for row, day in enumerate((date(2026, 6, 1), date(2026, 5, 1)), 2):
        _fill(wb, "Allocation Plan", row, {
            "Plan Name": "FY27", "Plan Date": day, "Product / Asset Class": "equity",
            "Target %": 50,
        })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    live = [r for r in _call(client, tokens, "GET", plans)
            if r["planName"].casefold() == "fy27" and r["status"] == "active"]  # fmt: skip
    assert [r["planDate"] for r in live] == ["2026-06-01"] and states()[newer] == "superseded"
    # The same file again, with its older plan: no further version of it, and still one active.
    before = states()
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Allocation Plan"]
    free = next(row for row in range(2, 50) if ws.cell(row, 1).value is None)
    _fill(wb, "Allocation Plan", free, {
        "Plan Name": "fy27", "Plan Date": date(2026, 5, 1), "Product / Asset Class": "equity",
        "Target %": 50,
    })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    assert states() == before
    # An older draft changed by an upload is still a draft: the active plan is newer.
    make("FY27", "2026-01-15", "draft")
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Allocation Plan"]
    row = next(r for r in range(2, 50) if str(ws.cell(r, 2).value)[:10] == "2026-01-15")
    _fill(wb, "Allocation Plan", row, {"Target %": 35})
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    mine = [p for p in _call(client, tokens, "GET", plans) if p["planDate"] == "2026-01-15"]
    assert [(p["status"], p["lines"][0]["targetPct"]) for p in mine] == [("draft", "35.000000")]


async def test_plan_against_actual(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    product = _call(client, tokens, "POST", "/products", "admin", name=f"Fund {tag}",
                    businessLine="pms", productType="pms")  # fmt: skip
    a = _stock(client, tokens, "Planned")
    first, second = date(2026, 11, 1), date(2026, 12, 1)
    cid = await _hold(
        client, tokens, factory, files,
        {"ACC-1": {"Product": product["name"]}, "ACC-2": {}, "ACC-3": {"Advised (Y/N)": "N"}},
        [("ACC-1", first, a, 1000, 1000, "Y"), ("ACC-1", second, a, 1400, 1500, "Y"),
         ("ACC-2", second, a, 500, 500, "Y"), ("ACC-3", second, a, 9000, 9000, "Y")],
    )  # fmt: skip
    plan = _call(
        client, tokens, "POST", f"/clients/{cid}/allocation-plans", planName="FY27",
        planDate="2026-11-15", lines=[
            {"productId": product["id"], "targetAmountInr": "1000", "lineType": "new_money",
             "deployByDate": "2026-12-10"},
            {"productId": product["id"], "targetAmountInr": "1500", "lineType": "hold"},
            {"assetClass": "equity", "targetAmountInr": "900", "lineType": "switch"},
            {"assetClass": "bond", "targetPct": "10"},
        ],
    )  # fmt: skip
    base = f"/clients/{cid}/allocation-plans/{plan['id']}/vs-actual"
    got = _call(client, tokens, "GET", f"{base}?date=2026-12-31", "viewer")
    assert got["advisedTotal"] == "2000.0000" and got["planDateAhead"] is False  # not ACC-3
    new, hold, equity, bond = got["lines"]
    assert (new["actualAmount"], new["gapAmount"], new["state"]) == (
        "400.0000", "600.0000", "partly",
    )  # fmt: skip
    assert new["overdue"] and new["overlaps"] and new["lateAccounts"] == []
    assert (hold["actualAmount"], hold["state"]) == ("1500.0000", "reached")
    # ACC-2 was first recorded after the plan date: it counts as new, and is named.
    assert (equity["actualAmount"], equity["state"]) == ("900.0000", "reached")
    assert equity["lateAccounts"] == [{"accountCode": "ACC-2", "firstDate": "2026-12-01"}]
    assert (bond["actualPct"], bond["state"]) == ("0.00", "not_started")
    assert got["counts"] == {"lines": 4, "reached": 2, "partly": 1, "notStarted": 1, "over": 0,
                             "unknown": 0, "overdue": 1}  # fmt: skip
    every = _call(client, tokens, "GET", f"/clients/{cid}/plans-vs-actual?date=2026-12-31")
    assert every == [got]
    # An investment recorded only from after the plan date: what the account held before is not
    # new money in the product.
    async with factory() as db:
        await db.execute(text("UPDATE ib_accounts SET product_id = NULL WHERE client_id = :c"),
                         {"c": cid})  # fmt: skip
        await db.execute(
            text("INSERT INTO ib_client_investments (account_id, product_id, start_date, currency, "
                 "status) SELECT id, :p, '2026-11-20', 'INR', 'active' FROM ib_accounts "
                 "WHERE client_id = :c AND account_code = 'ACC-1'"),
            {"c": cid, "p": product["id"]},
        )  # fmt: skip
        await db.commit()
    again = _call(client, tokens, "GET", f"{base}?date=2026-12-31")
    assert again["lines"][0]["actualAmount"] == "400.0000"
    early = _call(client, tokens, "GET", f"{base}?date=2026-11-10")
    assert early["planDateAhead"] and early["lines"][0]["actualAmount"] == "0.0000"
    _call(client, tokens, "GET", f"/clients/{cid}/allocation-plans/{uuid.uuid4()}/vs-actual",
          "viewer", 404)  # fmt: skip


async def test_concentration_across_clients_and_who_holds_an_instrument(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    # "Twin", which becomes "Big", sorts first in one client and has no sector of its own.
    big = _stock(client, tokens, "Zz Big", sector=f"Sector {tag}")
    small = _stock(client, tokens, "Small")
    twin = _stock(client, tokens, "Twin")
    fund = _instrument(client, tokens, name=f"Fund {tag}", assetClass="mutual_fund",
                       fundHouse=f"House {tag}")  # fmt: skip
    assert fund["fundHouse"] == f"House {tag}"
    day = date(2026, 12, 1)
    one = await _hold(client, tokens, factory, files, {"ACC-1": {}, "ACC-2": {}}, [
        ("ACC-1", day, big, 100, 200, "Y"), ("ACC-1", day, small, 100, 300, "Y"),
        ("ACC-2", day, big, 100, 50, "N"), ("ACC-2", day, twin, 100, 500, "Y"),
    ])  # fmt: skip
    two = await _hold(client, tokens, factory, files, {"ACC-1": {}},
                      [("ACC-1", day, twin, 100, 400, "Y")])  # fmt: skip
    # Both clients turn out to hold the same company.
    _call(client, tokens, "POST", f"/instruments/{twin['id']}/merge", "admin",
          targetId=big["id"], reason="Same company")  # fmt: skip

    def limits(value: float) -> None:
        r = client.put(f"{BASE}/admin/settings", headers=tokens["admin"], json={"values": {
            "single_stock_limit_pct": value, "sector_limit_pct": value,
            "fund_house_limit_pct": value,
        }})  # fmt: skip
        assert r.status_code == 200, r.text

    firm = _call(client, tokens, "GET", "/firm/concentration", "viewer")
    mine = next(p for p in firm["positions"] if p["instrumentId"] == big["id"])
    assert (mine["value"], mine["clients"], mine["accounts"]) == ("1100.0000", 2, 3)
    assert twin["id"] not in {p["instrumentId"] for p in firm["positions"]}
    assert firm["breaches"] == [] and firm["limits"]["stockPct"] is None  # 0: no limit
    assert next(s for s in firm["sectors"] if s["name"] == f"Sector {tag}")["value"] == "1100.0000"
    try:
        limits(69.5)
        firm = _call(client, tokens, "GET", "/firm/concentration", "viewer")
        over = {(b["clientId"], b["kind"], b["weightPct"]) for b in firm["breaches"]}
        assert {(one, "stock", "70.00"), (one, "sector", "70.00"),
                (two, "stock", "100.00")} <= over  # fmt: skip
        assert firm["limits"]["stockPct"] == "69.50"
        page = _call(client, tokens, "GET", f"/clients/{one}/consolidated", "viewer")
        assert {b["kind"] for b in page["concentration"]["breaches"]} == {"stock", "sector"}
    finally:
        limits(0)

    held = _call(client, tokens, "GET", f"/instruments/{big['id']}/holders", "viewer")
    assert (held["clients"], held["value"]) == (2, "1150.0000")
    assert [(h["clientId"], h["value"], h["advised"]) for h in held["holders"]] == [
        (one, "500.0000", True), (two, "400.0000", True), (one, "200.0000", True),
        (one, "50.0000", False),
    ]  # fmt: skip
    assert Decimal(held["quantity"]) == 40
    # The instrument that was merged shows the same.
    assert _call(client, tokens, "GET", f"/instruments/{twin['id']}/holders") == held
    _call(client, tokens, "GET", f"/instruments/{uuid.uuid4()}/holders", "viewer", 404)
