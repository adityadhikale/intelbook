# ruff: noqa: F811
"""The holdings rows of a pre-filled download (PLAN.md §9.5): written from the latest snapshot,
and a download uploaded unchanged changes nothing. Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date
from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.test_template_validate import put
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _clear_warnings,
    _download,
    _instrument,
    _issues,
    _new_client,
    _process,
    _send,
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

DAY = date(2026, 12, 1)


def _changes(client: TestClient, tokens: Tokens, uid: str) -> list[dict[str, Any]]:
    r = client.get(f"{BASE}/uploads/{uid}/changes", headers=tokens["analyst"],
                   params={"pageSize": 200})  # fmt: skip
    assert r.status_code == 200, r.text
    out: list[dict[str, Any]] = r.json()["data"]
    return [c for c in out if c["entityType"] == "holding_line"]


async def test_a_download_holds_the_latest_snapshot_and_uploads_back_unchanged(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    isin_a, isin_f = _valid_isin(uuid.uuid4().hex[:8]), _valid_isin(uuid.uuid4().hex[:8])
    alpha = _instrument(client, tokens, name=f"Pre Alpha {tag} Ltd", isin=isin_a)
    fund = _instrument(client, tokens, name=f"Pre Fund {tag}", isin=isin_f,
                       assetClass="mutual_fund")  # fmt: skip
    fd = _instrument(client, tokens, name=f"Pre FD {tag}", assetClass="fd")
    abroad = _instrument(client, tokens, name=f"Pre Abroad {tag} Inc", assetClass="us_equity")
    cid, code = _new_client(client, tokens)
    holder = {"holderCode": "H-P", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {"accountCode": "ACC-P", "holderId": h.json()["data"]["id"], "accountType": "demat",
            "provider": "Test Broker", "isAdvised": True}  # fmt: skip
    assert client.post(f"{BASE}/clients/{cid}/accounts", json=acct,
                       headers=tokens["analyst"]).status_code == 201  # fmt: skip

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    put(wb, "Equity", 2, account_code="ACC-P", as_of_date=DAY, instrument_name=alpha["name"],
        isin=isin_a, is_listed="Y", quantity=10, avg_cost=100, invested=1000, price=120,
        market_value=1200, return_1y_reported=12.5, pe_reported=22.333333333333332,
        source_text="Test broker")  # fmt: skip
    for row, folio, qty in ((2, "F-1", 5), (3, "F-2", 7)):
        put(wb, "Mutual Funds", row, account_code="ACC-P", as_of_date=DAY,
            instrument_name=fund["name"], isin=isin_f, folio=folio, quantity=qty,
            invested=qty * 100, market_value=qty * 110)  # fmt: skip
    put(wb, "Cash & Others", 2, account_code="ACC-P", as_of_date=DAY,
        instrument_name=fd["name"], cash_type="FD", invested=5000, market_value=5200,
        maturity_date=date(2027, 6, 30), rate=7.1)  # fmt: skip
    put(wb, "Global & Offshore", 2, account_code="ACC-P", as_of_date=DAY,
        instrument_name=abroad["name"], global_type="US Stock", quantity=3, invested=300,
        market_value=330, currency="USD", fx_rate=84.5,
        subscription_date=date(2025, 3, 4))  # fmt: skip
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    assert [
        i for i in _issues(client, tokens, up["id"]) if i["level"] in ("error", "decision")
    ] == []
    await _clear_warnings(client, tokens, up["id"])
    done = client.post(f"{BASE}/uploads/{up['id']}/commit", headers=tokens["analyst"])
    assert done.status_code == 200, done.text
    view = {"instrumentId": alpha["id"], "view": "accumulate"}
    r = client.post(f"{BASE}/clients/{cid}/client-views", json=view, headers=tokens["analyst"])
    assert r.status_code == 201, r.text

    # --- current data: every line is back on its sheet, with the view
    current = _download(client, tokens, cid, "current")
    book = load_workbook(BytesIO(current), data_only=True)
    equity = {c.value: book["Equity"].cell(row=2, column=i).value
              for i, c in enumerate(book["Equity"][1], start=1)}  # fmt: skip
    assert equity["Account Code"] == "ACC-P" and equity["ISIN"] == isin_a
    assert equity["CREST View"] == "Accumulate" and equity["Quantity"] == 10
    assert equity["1Y Return % (reported)"] == 12.5 and equity["Source"] == "Test broker"
    assert equity["As-of Date"].date() == DAY
    folios = {book["Mutual Funds"].cell(row=r, column=9).value for r in (2, 3)}
    assert folios == {"F-1", "F-2"} and book["Mutual Funds"]["A4"].value is None
    cash = {c.value: book["Cash & Others"].cell(row=2, column=i).value
            for i, c in enumerate(book["Cash & Others"][1], start=1)}  # fmt: skip
    assert cash["Type"] == "FD" and cash["Maturity Date"].date() == date(2027, 6, 30)

    # --- uploaded unchanged: nothing changes
    again = _send(client, tokens, current, "again.xlsx").json()["data"]
    await _process(factory, files, again["id"])
    assert [i for i in _issues(client, tokens, again["id"]) if i["level"] == "error"] == []
    lines = _changes(client, tokens, again["id"])
    assert len(lines) == 5 and {c["changeType"] for c in lines} == {"unchanged"}

    # --- one edited value: exactly one updated line
    wb = load_workbook(BytesIO(current))
    ws = wb["Equity"]
    headers = {c.value: c.column for c in ws[1]}
    ws.cell(row=2, column=headers["Quantity"], value=12)
    edited = BytesIO()
    wb.save(edited)
    third = _send(client, tokens, edited.getvalue(), "edited.xlsx").json()["data"]
    await _process(factory, files, third["id"])
    kinds = sorted(c["changeType"] for c in _changes(client, tokens, third["id"]))
    assert kinds == ["unchanged"] * 4 + ["updated"]

    # --- next update: no date, and the old price and value are notes on the empty cells
    nxt = load_workbook(BytesIO(_download(client, tokens, cid, "next")))
    ws = nxt["Equity"]
    headers = {c.value: c.column for c in ws[1]}
    assert ws.cell(row=2, column=headers["As-of Date"]).value is None
    assert ws.cell(row=2, column=headers["Quantity"]).value == 10
    value = ws.cell(row=2, column=headers["Current Value (₹)"])
    assert value.value is None and "1,200" in value.comment.text
    assert value.protection.locked is False  # it is typed into
    assert code in _download_name(client, tokens, cid)


def _download_name(client: TestClient, tokens: Tokens, cid: str) -> str:
    r = client.get(f"{BASE}/clients/{cid}/template", params={"mode": "next"},
                   headers=tokens["analyst"])  # fmt: skip
    return r.headers["content-disposition"]


async def test_edits_to_only_the_notes_or_the_sector_are_saved(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,
    owner: Any,
) -> None:  # fmt: skip
    tag = uuid.uuid4().hex[:6]
    isin = _valid_isin(uuid.uuid4().hex[:8])
    stock = _instrument(client, tokens, name=f"Notes Alpha {tag} Ltd", isin=isin)
    fund = _instrument(client, tokens, name=f"Notes Gold {tag} ETF", assetClass="etf",
                       isin=_valid_isin(uuid.uuid4().hex[:8]))  # fmt: skip
    cid, _ = _new_client(client, tokens)
    h = client.post(f"{BASE}/clients/{cid}/holders", headers=tokens["analyst"],
                    json={"holderCode": "H-N", "name": "Holder",
                          "holderType": "individual"})  # fmt: skip
    acct = {"accountCode": "ACC-N", "holderId": h.json()["data"]["id"], "accountType": "demat",
            "provider": "Test Broker", "isAdvised": True}  # fmt: skip
    r = client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])
    assert r.status_code == 201, r.text

    async def upload(etf: dict[str, Any] | None = None, **values: Any) -> tuple[Any, ...]:
        """Upload a download with `values` typed in; what is held afterwards."""
        wb = load_workbook(BytesIO(_download(client, tokens, cid)))
        put(wb, "Equity", 2, **values)
        put(wb, "ETFs", 2, **(etf or {}))
        out = BytesIO()
        wb.save(out)
        uid = _send(client, tokens, out.getvalue()).json()["data"]["id"]
        await _process(factory, files, uid)
        found = _issues(client, tokens, uid)
        assert [i["message"] for i in found if i["level"] == "error"] == []
        await _clear_warnings(client, tokens, uid)
        r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
        assert r.status_code == 200, r.text
        row = await owner.fetchrow(
            "SELECT s.version_num, l.notes, i.sector, i.data_version, i.verified_by "
            "FROM ib_holding_lines l JOIN ib_snapshots s ON s.id = l.snapshot_id "
            "JOIN ib_instruments i ON i.id = l.instrument_id "
            "WHERE i.id = $1 AND s.status = 'current'", uuid.UUID(stock["id"]),
        )  # fmt: skip
        return tuple(row)

    first = {"account_code": "ACC-N", "as_of_date": DAY, "instrument_name": stock["name"],
             "isin": isin, "is_listed": "Y", "quantity": 10, "invested": 1000,
             "market_value": 1200}  # fmt: skip
    etf = {**first, "instrument_name": fund["name"], "isin": fund["isin"],
           "realised_pnl_reported": 1234.56789, "etf_type": "equity"}  # fmt: skip
    del etf["is_listed"]
    version, notes, sector, instrument_version, verified_by = await upload(etf, **first)
    assert (version, notes, sector) == (1, None, None)

    held = await upload({"realised_pnl_reported": 1300, "source_text": "Broker 1-Dec"},
                        notes="Call first")  # fmt: skip
    assert held[:3] == (2, "Call first", None)
    # The sector belongs to the instrument: filled in when it has none (the line is unchanged)...
    # A commit does not wait for an instrument someone else is changing: it leaves it alone.
    async with owner.transaction():
        await owner.execute("SELECT 1 FROM ib_instruments WHERE id = $1 FOR NO KEY UPDATE",
                            uuid.UUID(stock["id"]))  # fmt: skip
        held = await upload(sector="Banks")
    assert held == (2, "Call first", None, instrument_version, verified_by)
    held = await upload(sector="Banks")
    assert held == (2, "Call first", "Banks", instrument_version + 1, verified_by)
    # ...and never overwritten by a file.
    held = await upload(sector="Metals")
    assert held == (2, "Call first", "Banks", instrument_version + 1, verified_by)
    trail = await owner.fetch(
        "SELECT after_state::text AS a FROM ib_audit_log WHERE entity_type = 'instrument' "
        "AND event_type = 'UPDATE' AND entity_id = $1", uuid.UUID(stock["id"]),
    )  # fmt: skip
    assert len(trail) == 1 and "Banks" in trail[0]["a"]

    versions = client.get(f"{BASE}/clients/{cid}/accounts", headers=tokens["analyst"])
    account = versions.json()["data"][0]["id"]
    snaps = client.get(f"{BASE}/accounts/{account}/snapshots", headers=tokens["analyst"])
    ids = {x["versionNum"]: x["id"] for x in snaps.json()["data"]}
    diff = client.get(f"{BASE}/snapshots/diff", params={"from": ids[1], "to": ids[2]},
                      headers=tokens["analyst"])  # fmt: skip
    changed = {r["instrumentName"]: r for r in diff.json()["data"]["rows"]}
    row = changed[stock["name"]]
    assert row["changedFields"] == ["notes"] and row["after"]["notes"] == "Call first"
    row = changed[fund["name"]]
    assert set(row["changedFields"]) == {"realisedPnlReported", "sourceText"}
    assert row["before"]["realisedPnlReported"] == "1234.5679"  # and the same file was unchanged


async def test_a_new_instrument_on_two_rows_keeps_the_sector_of_either(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,
    owner: Any,
) -> None:  # fmt: skip
    name = f"Twice New {uuid.uuid4().hex[:6]} Ltd"
    cid, _ = _new_client(client, tokens)
    h = client.post(f"{BASE}/clients/{cid}/holders", headers=tokens["analyst"],
                    json={"holderCode": "H-T", "name": "Holder",
                          "holderType": "individual"})  # fmt: skip
    for code in ("ACC-1", "ACC-2"):
        r = client.post(f"{BASE}/clients/{cid}/accounts", headers=tokens["analyst"],
                        json={"accountCode": code, "holderId": h.json()["data"]["id"],
                              "accountType": "demat", "provider": "Test Broker",
                              "isAdvised": True})  # fmt: skip
        assert r.status_code == 201, r.text
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    for row, code, sector in ((2, "ACC-1", "-"), (3, "ACC-2", "Banks")):
        put(wb, "Equity", row, account_code=code, as_of_date=DAY, instrument_name=name,
            is_listed="Y", quantity=10, invested=1000, market_value=1200,
            sector=sector)  # fmt: skip
    out = BytesIO()
    wb.save(out)
    uid = _send(client, tokens, out.getvalue()).json()["data"]["id"]
    await _process(factory, files, uid)
    changes = client.get(f"{BASE}/uploads/{uid}/changes", params={"sheet": "Equity"},
                         headers=tokens["analyst"]).json()["data"]  # fmt: skip
    for change in changes:
        r = client.post(f"{BASE}/uploads/{uid}/matches/{change['id']}", json={"action": "create"},
                        headers=tokens["analyst"])  # fmt: skip
        assert r.status_code == 200, r.text
    client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
    await _process(factory, files, uid)
    await _clear_warnings(client, tokens, uid)
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    made = await owner.fetch("SELECT sector FROM ib_instruments WHERE name = $1", name)
    assert [m["sector"] for m in made] == ["Banks"]
