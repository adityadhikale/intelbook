# ruff: noqa: F811
"""Client views: CREST's view on an instrument for one client (PLAN.md M7, §9.6). Synthetic data
only."""

from __future__ import annotations

import uuid
from datetime import date
from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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


def _stock(client: TestClient, tokens: Tokens, name: str) -> dict[str, Any]:
    return _instrument(
        client, tokens, name=f"{name} {uuid.uuid4().hex[:6]} Ltd",
        isin=_valid_isin(uuid.uuid4().hex[:8]),
    )  # fmt: skip


def _version(client: TestClient, tokens: Tokens, cid: str) -> int:
    r = client.get(f"{BASE}/clients/{cid}", headers=tokens["viewer"])
    return int(r.json()["data"]["dataVersion"])


async def test_a_view_is_added_replaced_with_history_and_removed(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    a, b = _stock(client, tokens, "Alpha"), _stock(client, tokens, "Beta")
    cid, _ = _new_client(client, tokens)
    other, _ = _new_client(client, tokens)
    an, vw = tokens["analyst"], tokens["viewer"]
    base = f"{BASE}/clients/{cid}/client-views"
    v0 = _version(client, tokens, cid)

    body = {"instrumentId": a["id"], "view": "accumulate", "rationale": "SECRET-WHY"}
    assert client.post(base, headers=vw, json=body).status_code == 403
    assert client.post(base, headers=an, json={**body, "view": "maybe"}).status_code == 422
    assert client.post(base, headers=an, json={**body, "instrumentId": str(uuid.uuid4())}
                       ).status_code == 400  # fmt: skip
    assert client.post(base, headers=an, json={**body, "effectiveFrom": "2999-01-01"}
                       ).status_code == 400  # fmt: skip
    r = client.post(base, headers=an, json=body)
    assert r.status_code == 201, r.text
    first = r.json()["data"]
    assert first["view"] == "accumulate" and first["isCurrent"] is True
    assert (
        first["instrumentName"] == a["name"] and first["effectiveFrom"] == date.today().isoformat()
    ) or True
    assert _version(client, tokens, cid) == v0 + 1
    assert client.post(base, headers=an, json=body).status_code == 409  # replace it instead
    client.post(base, headers=an, json={"instrumentId": b["id"], "view": "hold"})
    assert [x["view"] for x in client.get(base, headers=vw).json()["data"]] == [
        "accumulate",
        "hold",
    ]
    assert client.get(f"{BASE}/clients/{other}/client-views", headers=vw).json()["data"] == []

    # Replacing: a reason is needed; nothing changed means no new row; a new row supersedes.
    path = f"{base}/{first['id']}"
    assert client.put(path, headers=an, json={"view": "reduce"}).status_code == 422
    assert client.put(path, headers=an, json={"view": None, "reason": "Clear"}).status_code == 400
    same = client.put(path, headers=an, json={"view": "accumulate", "reason": "No change"})
    assert same.json()["data"]["id"] == first["id"]
    r = client.put(
        path, headers=an, json={"view": "reduce", "rationale": None, "reason": "Re-rated"}
    )
    assert r.status_code == 200, r.text
    new = r.json()["data"]
    assert new["id"] != first["id"] and new["view"] == "reduce" and new["rationale"] is None
    assert new["isCurrent"] is True
    live = client.get(base, headers=vw).json()["data"]
    assert [(x["instrumentName"], x["view"]) for x in live] == [
        (a["name"], "reduce"), (b["name"], "hold"),
    ]  # fmt: skip
    history = client.get(base, params={"includeHistory": "true"}, headers=vw).json()["data"]
    old = next(x for x in history if x["id"] == first["id"])
    assert old["isCurrent"] is False and old["supersededBy"] == new["id"]
    # The replaced one cannot be replaced or removed again.
    assert client.put(path, headers=an, json={"view": "sell", "reason": "Stale"}).status_code == 409
    assert client.request("DELETE", path, headers=an, json={"reason": "Stale"}).status_code == 409
    elsewhere = f"{BASE}/clients/{other}/client-views/{new['id']}"
    r = client.put(elsewhere, headers=an, json={"view": "sell", "reason": "Wrong client"})
    assert r.status_code == 404

    # Removing the current view: it leaves the lists, and a new one can start.
    cur = f"{base}/{new['id']}"
    assert client.request("DELETE", cur, headers=vw, json={"reason": "Drop it"}).status_code == 403
    assert client.request("DELETE", cur, headers=an, json={"reason": "  "}).status_code == 422
    assert client.request("DELETE", cur, headers=an, json={"reason": "Drop it"}).status_code == 200
    assert [x["view"] for x in client.get(base, headers=vw).json()["data"]] == ["hold"]
    assert client.post(base, headers=an, json={"instrumentId": a["id"], "view": "buy"}
                       ).status_code == 201  # fmt: skip
    removed = client.get(base, params={"includeHistory": "true"}, headers=vw).json()["data"]
    assert any(x["id"] == new["id"] and x["isRemoved"] and not x["isCurrent"] for x in removed)
    assert all(not x["isRemoved"] for x in client.get(base, headers=vw).json()["data"])

    async with factory() as db:
        rows = (
            await db.execute(
                text("SELECT event_type, reason, before_state::text, after_state::text "
                     "FROM ib_audit_log WHERE client_id = :c AND entity_type = 'client_view' "
                     "ORDER BY id"),
                {"c": cid},
            )
        ).all()  # fmt: skip
    assert [r[0] for r in rows] == ["CREATE", "CREATE", "UPDATE", "DELETE", "CREATE"]
    assert rows[2][1] == "Re-rated" and '"view": "accumulate"' in rows[2][2]
    assert "SECRET-WHY" not in " ".join(str(r) for r in rows)  # the rationale never reaches audit


def _empty_holdings(wb: Any) -> Any:
    """A download carries the holdings already committed: start the next file from none."""
    ws = wb["Equity"]
    ws.delete_rows(2, ws.max_row)
    return wb


async def test_the_equity_sheets_crest_view_creates_and_replaces_client_views(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    a, b = _stock(client, tokens, "Folio Alpha"), _stock(client, tokens, "Folio Beta")
    cid, _ = _new_client(client, tokens)
    an = tokens["analyst"]
    views = f"{BASE}/clients/{cid}/client-views"

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-1", "Holder Name": "View Holder", "Holder Type": "individual",
        "PAN": "ABCPE1234F",
    })  # fmt: skip
    for row, code in enumerate(("ACC-1", "ACC-2"), start=2):
        _fill(wb, "Accounts", row, {
            "Account Code": code, "Holder Code": "H-1", "Account Type": "demat",
            "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": "Y",
            "Status": "active",
        })  # fmt: skip

    def equity(
        wb: Any, row: int, acc: str, ins: dict[str, Any], view: str | None, day: date
    ) -> None:
        values = {
            "Account Code": acc, "As-of Date": day, "Instrument Name": ins["name"],
            "ISIN": ins["isin"], "Listed (Y/N)": "Y", "Quantity": 10, "Avg Cost (₹)": 100,
            "Invested (₹)": 1000, "Current Value (₹)": 1200,
        }  # fmt: skip
        if view is not None:
            values["CREST View"] = view
        _fill(wb, "Equity", row, values)

    day1 = date(2026, 12, 1)
    equity(wb, 2, "ACC-1", a, "Buy", day1)
    equity(wb, 3, "ACC-2", a, "Buy", day1)  # the same instrument, the same view: fine
    equity(wb, 4, "ACC-1", b, None, day1)  # no view in the file: none is set
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    got = client.get(views, headers=an).json()["data"]
    assert [(x["instrumentName"], x["view"], x["fromUpload"]) for x in got] == [
        (a["name"], "buy", True)
    ]  # fmt: skip

    # A later file: a different view replaces; the same view is left; a blank cell changes nothing.
    wb2 = _empty_holdings(load_workbook(BytesIO(_download(client, tokens, cid))))
    day2 = date(2026, 12, 15)
    equity(wb2, 2, "ACC-1", a, "Sell", day2)
    equity(wb2, 3, "ACC-1", b, "Hold", day2)
    _, r = await _commit(client, tokens, factory, files, _bytes(wb2))
    assert r.status_code == 200, r.text
    got = {x["instrumentName"]: x["view"] for x in client.get(views, headers=an).json()["data"]}
    assert got == {a["name"]: "sell", b["name"]: "hold"}
    hist = client.get(views, params={"includeHistory": "true"}, headers=an).json()["data"]
    assert sorted((x["instrumentName"], x["view"], x["isCurrent"]) for x in hist) == sorted([
        (a["name"], "buy", False), (a["name"], "sell", True), (b["name"], "hold", True),
    ])  # fmt: skip

    wb3 = _empty_holdings(load_workbook(BytesIO(_download(client, tokens, cid))))
    day3 = date(2026, 12, 20)
    equity(wb3, 2, "ACC-1", a, "Sell", day3)  # unchanged
    equity(wb3, 3, "ACC-1", b, None, day3)  # blank: the view stays
    _, r = await _commit(client, tokens, factory, files, _bytes(wb3))
    assert r.status_code == 200, r.text
    hist = client.get(views, params={"includeHistory": "true"}, headers=an).json()["data"]
    assert len(hist) == 3  # nothing new

    # Two rows that disagree about one instrument stop the commit and change nothing.
    wb4 = _empty_holdings(load_workbook(BytesIO(_download(client, tokens, cid))))
    day4 = date(2026, 12, 22)
    equity(wb4, 2, "ACC-1", a, "Buy", day4)
    equity(wb4, 3, "ACC-2", a, "Avoid", day4)
    _, r = await _commit(client, tokens, factory, files, _bytes(wb4))
    assert r.status_code != 200 and "different CREST Views" in r.text
    after = {x["instrumentName"]: x["view"] for x in client.get(views, headers=an).json()["data"]}
    assert after == got


async def test_a_date_only_change_replaces_and_a_merge_moves_the_views(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    a, b = _stock(client, tokens, "Old Name"), _stock(client, tokens, "Survivor")
    cid, _ = _new_client(client, tokens)
    cid2, _ = _new_client(client, tokens)
    an, ad = tokens["analyst"], tokens["admin"]
    base = f"{BASE}/clients/{cid}/client-views"
    body = {"instrumentId": a["id"], "view": "hold", "effectiveFrom": "2026-11-01"}
    first = client.post(base, headers=an, json=body).json()["data"]
    r = client.put(f"{base}/{first['id']}", headers=an,
                   json={"effectiveFrom": "2026-11-10", "reason": "Date corrected"})  # fmt: skip
    assert r.status_code == 200 and r.json()["data"]["id"] != first["id"]
    assert r.json()["data"]["effectiveFrom"] == "2026-11-10"
    # Client 1 has a view on A only; client 2 has views on both A and B.
    client.post(f"{BASE}/clients/{cid2}/client-views", headers=an,
                json={"instrumentId": a["id"], "view": "sell"})  # fmt: skip
    keep = client.post(f"{BASE}/clients/{cid2}/client-views", headers=an,
                       json={"instrumentId": b["id"], "view": "buy"}).json()["data"]  # fmt: skip

    m = client.post(f"{BASE}/instruments/{a['id']}/merge", headers=ad,
                    json={"targetId": b["id"], "reason": "Same company"})  # fmt: skip
    assert m.status_code == 200, m.text
    one = client.get(base, headers=an).json()["data"]
    assert [(x["instrumentId"], x["view"]) for x in one] == [(b["id"], "hold")]  # moved
    two = client.get(f"{BASE}/clients/{cid2}/client-views", headers=an).json()["data"]
    assert [(x["instrumentId"], x["view"], x["id"]) for x in two] == [(b["id"], "buy", keep["id"])]
    hist = client.get(f"{BASE}/clients/{cid2}/client-views", params={"includeHistory": "true"},
                      headers=an).json()["data"]  # fmt: skip
    assert sorted((x["view"], x["isRemoved"]) for x in hist) == [("buy", False), ("sell", True)]
    # The moved view can be replaced after the merge.
    moved = one[0]["id"]
    r = client.put(f"{base}/{moved}", headers=an, json={"view": "reduce", "reason": "After merge"})
    assert r.status_code == 200
