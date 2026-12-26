# ruff: noqa: F811
"""Committing the sheets that are not holdings (PLAN.md §9.6, §10.7). Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.fill_template import fill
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
    pytestmark,
    tokens,
    users,
)

PAN = "ABCPE1234F"  # a made-up PAN; the 4th letter P is an individual


def _fill(wb: Workbook, sheet: str, row: int, values: dict[str, Any]) -> None:
    ws = wb[sheet]
    headers = {str(c.value): c.column for c in ws[1] if c.value}
    for header, value in values.items():
        cell = ws.cell(row, headers[header])
        cell.value = value
        if "%" in header:
            cell.number_format = "0.00"  # percentage points, as typed


def _bytes(wb: Workbook) -> bytes:
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


async def _commit(
    client: TestClient, tokens: Tokens, factory: Any, files: Any, data: bytes, who: str = "analyst"
) -> tuple[str, Any]:
    uid = _send(client, tokens, data, who=who).json()["data"]["id"]
    await _process(factory, files, uid)
    await _clear_warnings(client, tokens, uid)
    return uid, client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens[who])


async def test_a_new_client_file_applies_every_sheet_with_its_holdings(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from app.models.account import Account
    from app.models.client import Client
    from app.models.holder import Holder
    from app.models.holdings import CashFlow, HoldingLine, PmsStatementSummary, Snapshot
    from app.models.product import ClientInvestment, FeeSchedule

    tag = uuid.uuid4().hex[:6]
    product = client.post(
        f"{BASE}/products",
        json={"name": f"Apply Fund {tag}", "businessLine": "pms", "productType": "pms"},
        headers=tokens["admin"],
    ).json()["data"]
    isin = _valid_isin(uuid.uuid4().hex[:8])
    stock = _instrument(client, tokens, name=f"Apply Stock {tag} Ltd", isin=isin)
    cid, _ = _new_client(client, tokens)

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-N1", "Holder Name": "New Holder", "Holder Type": "individual",
        "PAN": PAN,
    })  # fmt: skip
    _fill(wb, "Accounts", 2, {
        "Account Code": "ACC-N1", "Holder Code": "H-N1", "Account Type": "demat",
        "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": "Y", "Status": "active",
    })  # fmt: skip
    _fill(wb, "Accounts", 3, {
        "Account Code": "ACC-N2", "Holder Code": "H-N1", "Account Type": "pms",
        "Provider": "Test PMS", "Currency": "INR", "Advised (Y/N)": "N", "Status": "active",
        "Product": product["name"],
    })  # fmt: skip
    _fill(wb, "Products & Fees", 2, {
        "Account Code": "ACC-N2", "Product": product["name"], "Start Date": date(2026, 4, 1),
        "Committed Amount (₹)": 1_000_000, "Management Fee %": 1.5,
        "Effective From": date(2026, 4, 1),
    })  # fmt: skip
    _fill(wb, "PMS Summary", 2, {
        "Account Code": "ACC-N2", "As-of Date": date(2026, 12, 1), "Product": product["name"],
        "Total Portfolio Value (₹)": 2_500_000, "Reported Return %": 12.5,
    })  # fmt: skip
    _fill(wb, "Cash Flows", 2, {
        "Account Code": "ACC-N2", "Date": date(2026, 5, 1), "Type": "deposit", "Amount": 500_000,
        "Currency": "INR",
    })  # fmt: skip
    ws = wb["Equity"]
    ws["A2"], ws["B2"], ws["C2"], ws["D2"] = "ACC-N1", date(2026, 12, 1), stock["name"], isin
    ws["F2"], ws["G2"], ws["I2"], ws["K2"] = "Y", 10, 1000, 1200

    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    review = client.get(f"{BASE}/uploads/{uid}/review", headers=tokens["analyst"]).json()["data"]
    codes = {b["code"] for b in review["blockers"]}
    assert "other_sheets" not in codes and "new_account" not in codes, codes
    await _clear_warnings(client, tokens, uid)
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text

    async with factory() as db:
        holder = (await db.execute(select(Holder).where(Holder.holder_code == "H-N1"))).scalar_one()
        assert holder.client_id == uuid.UUID(cid) and holder.pan_last_four == "234F"
        accounts = {
            a.account_code: a
            for a in (
                await db.execute(select(Account).where(Account.client_id == uuid.UUID(cid)))
            ).scalars()
        }
        assert set(accounts) == {"ACC-N1", "ACC-N2"}
        assert accounts["ACC-N2"].product_id == uuid.UUID(product["id"])
        assert accounts["ACC-N1"].is_advised is True and accounts["ACC-N2"].is_advised is False

        snap = (
            await db.execute(select(Snapshot).where(Snapshot.account_id == accounts["ACC-N1"].id))
        ).scalar_one()
        assert (snap.version_num, snap.status, snap.line_count) == (1, "current", 1)
        line = (
            await db.execute(select(HoldingLine).where(HoldingLine.snapshot_id == snap.id))
        ).scalar_one()
        assert line.instrument_id == uuid.UUID(stock["id"])

        inv = (
            await db.execute(
                select(ClientInvestment).where(ClientInvestment.account_id == accounts["ACC-N2"].id)
            )
        ).scalar_one()
        assert inv.committed_amount == Decimal(1_000_000) and inv.status == "active"
        fee = (
            await db.execute(select(FeeSchedule).where(FeeSchedule.scope_id == inv.id))
        ).scalar_one()
        assert fee.management_fee_pct == Decimal("1.5") and fee.fee_party == "product_manager"
        assert fee.approved_by is None  # an Analyst's terms wait for an Admin

        pms = (
            await db.execute(
                select(PmsStatementSummary).where(
                    PmsStatementSummary.account_id == accounts["ACC-N2"].id
                )
            )
        ).scalar_one()
        assert pms.total_value == Decimal(2_500_000)
        assert pms.return_reported == Decimal("12.5")  # percentage points, as typed
        assert pms.upload_id == uuid.UUID(uid)
        flow = (
            await db.execute(select(CashFlow).where(CashFlow.account_id == accounts["ACC-N2"].id))
        ).scalar_one()
        assert (flow.flow_type, flow.amount, flow.amount_inr) == (
            "deposit", Decimal(500_000), Decimal(500_000),
        )  # fmt: skip
        assert flow.is_external is True and flow.source == "template"

        trail = (
            await db.execute(
                text("SELECT after_state::text FROM ib_audit_log WHERE client_id = :c"),
                {"c": uuid.UUID(cid)},
            )
        ).scalars()
        joined = " ".join(t or "" for t in trail)
        assert PAN not in joined and "ACC-N2" in joined  # entities audited, PAN never in clear
        version = (
            await db.execute(select(Client.data_version).where(Client.id == uuid.UUID(cid)))
        ).scalar_one()
        assert version >= 1

    # The same file again changes nothing and is not blocked by the other sheets.
    _uid2, again = await _commit(client, tokens, factory, files, _bytes(wb))
    assert again.status_code == 409  # a stale file: nothing is applied twice
    async with factory() as db:
        count = (
            await db.execute(
                text("SELECT count(*) FROM ib_cash_flows WHERE account_id = :a"),
                {"a": accounts["ACC-N2"].id},
            )
        ).scalar_one()
        assert count == 1

    # An update: the reported return is corrected (still stored as points).
    wb2 = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb2, "PMS Summary", 2, {
        "Account Code": "ACC-N2", "As-of Date": date(2026, 12, 1), "Product": product["name"],
        "Total Portfolio Value (₹)": 2_500_000, "Reported Return %": 13.25,
    })  # fmt: skip
    _uid3, r = await _commit(client, tokens, factory, files, _bytes(wb2))
    errs = [i["message"] for i in _issues(client, tokens, _uid3) if i["level"] == "error"]
    assert r.status_code == 200, (r.text, errs)
    async with factory() as db:
        value = (
            await db.execute(
                select(PmsStatementSummary.return_reported).where(
                    PmsStatementSummary.account_id == accounts["ACC-N2"].id
                )
            )
        ).scalar_one()
        assert value == Decimal("13.25")


async def test_ticked_missing_items_are_closed_not_deleted_and_a_failure_rolls_back(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from app.models.account import Account
    from app.models.holder import Holder

    cid, _ = _new_client(client, tokens)
    ids: dict[str, str] = {}
    for code in ("H-A", "H-B", "H-C"):
        body = {"holderCode": code, "name": f"Holder {code}", "holderType": "individual"}
        made = client.post(f"{BASE}/clients/{cid}/holders", json=body, headers=tokens["analyst"])
        ids[code] = made.json()["data"]["id"]
    for code, holder in (("ACC-A", "H-A"), ("ACC-B", "H-B")):
        body = {
            "accountCode": code, "holderId": ids[holder], "accountType": "demat",
            "provider": "Test Broker", "isAdvised": True,
        }  # fmt: skip
        client.post(f"{BASE}/clients/{cid}/accounts", json=body, headers=tokens["analyst"])

    def blank(wb: Workbook, sheet: str, code: str) -> None:
        ws = wb[sheet]
        row = next(r for r in range(2, 12) if ws.cell(r, 1).value == code)
        for c in range(1, ws.max_column + 1):
            ws.cell(row, c).value = None

    async def upload(wb: Workbook) -> str:
        uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
        await _process(factory, files, uid)
        return str(uid)

    def tick(uid: str, sheet: str, key: str, who: str = "analyst") -> None:
        rows = client.get(
            f"{BASE}/uploads/{uid}/changes", params={"sheet": sheet}, headers=tokens["analyst"]
        ).json()["data"]
        missing = next(c for c in rows if c["changeType"] == "missing" and c["naturalKey"] == key)
        done = client.post(
            f"{BASE}/uploads/{uid}/missing/{missing['id']}",
            json={"apply": True},
            headers=tokens[who],
        )
        assert done.status_code == 200

    # A failure after other changes: H-B still has ACC-B, so it cannot be removed; the new
    # holder H-NEW, added by the same file, must not be kept.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    blank(wb, "Holders", "H-B")
    _fill(wb, "Holders", 5, {"Holder Code": "H-NEW", "Holder Name": "N", "Holder Type": "huf"})
    uid = await upload(wb)
    tick(uid, "Holders", "h-b", "admin")
    await _clear_warnings(client, tokens, uid)
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 409 and "still have accounts" in r.json()["message"]
    assert "holder_accounts" in {e["code"] for e in r.json()["errors"]}
    async with factory() as db:
        codes = set((await db.execute(select(Holder.holder_code))).scalars())
        assert "H-NEW" not in codes
        row = (await db.execute(select(Holder).where(Holder.holder_code == "H-B"))).scalar_one()
        assert row.is_deleted is False
    client.post(f"{BASE}/uploads/{uid}/discard", json={}, headers=tokens["analyst"])

    # Ticked: ACC-B is closed (not deleted); H-C, with no account, is soft-deleted.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    blank(wb, "Accounts", "ACC-B")
    blank(wb, "Holders", "H-C")
    uid = await upload(wb)
    tick(uid, "Accounts", "acc-b")
    tick(uid, "Holders", "h-c", "admin")
    await _clear_warnings(client, tokens, uid)
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    async with factory() as db:
        acc_b = (
            await db.execute(select(Account).where(Account.account_code == "ACC-B"))
        ).scalar_one()
        assert acc_b.status == "closed" and acc_b.closed_on is not None and not acc_b.is_deleted
        acc_a = (
            await db.execute(select(Account).where(Account.account_code == "ACC-A"))
        ).scalar_one()
        assert acc_a.status == "active"  # listed in the file: untouched
        h_c = (await db.execute(select(Holder).where(Holder.holder_code == "H-C"))).scalar_one()
        assert h_c.is_deleted is True and "Not in upload" in (h_c.deleted_reason or "")
        h_b = (await db.execute(select(Holder).where(Holder.holder_code == "H-B"))).scalar_one()
        assert h_b.is_deleted is False  # never ticked

    # Not ticked, a missing row changes nothing.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    blank(wb, "Holders", "H-A")
    uid, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    async with factory() as db:
        h_a = (await db.execute(select(Holder).where(Holder.holder_code == "H-A"))).scalar_one()
        assert h_a.is_deleted is False


async def test_holdings_for_an_unknown_account_still_block_the_commit(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    isin = _valid_isin(uuid.uuid4().hex[:8])
    stock = _instrument(client, tokens, name=f"Ghost Stock {uuid.uuid4().hex[:6]} Ltd", isin=isin)
    ws = wb["Equity"]
    ws["A2"], ws["B2"], ws["C2"], ws["D2"] = "ACC-GHOST", date(2026, 12, 1), stock["name"], isin
    ws["F2"], ws["G2"], ws["I2"], ws["K2"] = "Y", 1, 10, 12
    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    review = client.get(f"{BASE}/uploads/{uid}/review", headers=tokens["analyst"]).json()["data"]
    codes = {b["code"] for b in review["blockers"]}
    # An error (E-207: the account is nowhere) or the new-account blocker: never committable.
    assert client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"]).status_code == 409
    assert "errors" in codes


async def test_the_review_reports_what_the_commit_would_refuse(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    """E-216 to E-219: against the account as IntelBook has it, and never for a row that is as
    IntelBook has it (here a summary whose product was deleted since)."""
    tag = uuid.uuid4().hex[:6]
    made = [
        client.post(
            f"{BASE}/products",
            json={"name": f"{name} {tag}", "businessLine": "pms", "productType": "pms"},
            headers=tokens["admin"],
        ).json()["data"]
        for name in ("Kept  Fund", "Gone Fund")  # two spaces, as someone may type
    ]
    kept, gone = made[0]["name"], made[1]["name"]
    cid, _ = _new_client(client, tokens)
    common = {"Holder Code": "H-R1", "Provider": "Test", "Currency": "INR", "Advised (Y/N)": "Y"}
    pms = {**common, "Account Code": "ACC-R1", "Account Type": "pms", "Status": "active"}
    shut = {**common, "Account Code": "ACC-R2", "Account Type": "demat"}
    summary = {
        "Account Code": "ACC-R1", "As-of Date": date(2026, 12, 1), "Product": gone,
        "Total Portfolio Value (₹)": 100,
    }  # fmt: skip

    def fresh(*accounts: dict[str, Any], summaries: list[dict[str, Any]]) -> bytes:
        wb = load_workbook(BytesIO(_download(client, tokens, cid, "blank")))
        client_fields = {"Client Name": "Dummy", "Client Type": "family", "Status": "active"}
        fill(wb, {"Client": [{"set": client_fields}]})
        _fill(wb, "Holders", 2, {
            "Holder Code": "H-R1", "Holder Name": "Dummy", "Holder Type": "individual",
        })  # fmt: skip
        for row, values in enumerate(accounts, 2):
            _fill(wb, "Accounts", row, values)
        for row, values in enumerate(summaries, 2):
            _fill(wb, "PMS Summary", row, values)
        return _bytes(wb)

    async def errors(data: bytes) -> list[tuple[str, str, int]]:
        uid = _send(client, tokens, data).json()["data"]["id"]
        await _process(factory, files, uid)
        found = _issues(client, tokens, uid)
        return sorted(
            (i["code"], i["sheetName"], i["rowNumber"]) for i in found if i["level"] == "error"
        )

    closed = {"Status": "closed", "Closed On": date(2026, 6, 30)}
    first = fresh({**pms, "Product": kept}, {**shut, **closed}, summaries=[summary])
    _, done = await _commit(client, tokens, factory, files, first)
    assert done.status_code == 200, done.text
    r = client.request(
        "DELETE", f"{BASE}/products/{made[1]['id']}", json={"reason": "Test"},
        headers={**tokens["admin"], "If-Match": str(made[1].get("dataVersion", 0))},
    )  # fmt: skip
    assert r.status_code == 200, r.text

    # Only the label changes: the product is the one IntelBook has.
    label = {**pms, "Product": kept, "Account Label": "New label"}
    assert await errors(fresh(label, summaries=[])) == []

    # As IntelBook has it, with the product left blank: nothing to refuse, and it commits.
    same = fresh(pms, {**shut, **closed}, summaries=[summary])
    assert await errors(same) == []
    _, done = await _commit(client, tokens, factory, files, same)
    assert done.status_code == 200, done.text

    changed = fresh(
        {**pms, "Product": f"Unknown {tag}"},
        {**shut, "Status": "active"},
        {**pms, "Account Code": "ACC-R3"},
        {**shut, "Account Code": "ACC-R4", "Status": "closed", "Closed On": date(2099, 1, 1)},
        summaries=[{**summary, "Total Portfolio Value (₹)": 200}],
    )
    assert await errors(changed) == [
        ("E-216", "Accounts", 4),
        ("E-217", "Accounts", 3),
        ("E-218", "Accounts", 5),
        ("E-219", "Accounts", 2),
        ("E-219", "PMS Summary", 2),
    ]


async def test_the_review_reports_fee_rows_the_commit_would_refuse(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    """E-221 to E-224 and E-242, against the investments and fee terms IntelBook has."""
    tag = uuid.uuid4().hex[:6]
    kept, shut = (
        client.post(
            f"{BASE}/products",
            json={"name": f"{name} {tag}", "businessLine": "pms", "productType": "pms"},
            headers=tokens["admin"],
        ).json()["data"]
        for name in ("Fee Fund", "Shut Fund")
    )
    cid, _ = _new_client(client, tokens)
    start = date(2026, 4, 1)
    row = {"Account Code": "ACC-F1", "Start Date": start, "Effective From": start}
    fees = {**row, "Product": kept["name"], "Management Fee %": 1.5, "CREST Fee %": 0.5}
    old = {**row, "Product": shut["name"], "Management Fee %": 1}

    def filled(*rows: dict[str, Any]) -> bytes:
        wb = load_workbook(BytesIO(_download(client, tokens, cid, "blank")))
        client_fields = {"Client Name": "Dummy", "Client Type": "family", "Status": "active"}
        fill(wb, {"Client": [{"set": client_fields}]})
        _fill(wb, "Holders", 2, {
            "Holder Code": "H-F1", "Holder Name": "Dummy", "Holder Type": "individual",
        })  # fmt: skip
        _fill(wb, "Accounts", 2, {
            "Account Code": "ACC-F1", "Holder Code": "H-F1", "Account Type": "demat",
            "Provider": "Test", "Currency": "INR", "Advised (Y/N)": "Y", "Status": "active",
        })  # fmt: skip
        for number, values in enumerate(rows, 2):
            _fill(wb, "Products & Fees", number, values)
        return _bytes(wb)

    async def errors(*rows: dict[str, Any]) -> list[tuple[str, int]]:
        uid = _send(client, tokens, filled(*rows)).json()["data"]["id"]
        await _process(factory, files, uid)
        found = _issues(client, tokens, uid)
        return sorted((i["code"], i["rowNumber"]) for i in found if i["level"] == "error")

    _, done = await _commit(client, tokens, factory, files, filled(fees, old))
    assert done.status_code == 200, done.text
    r = client.put(
        f"{BASE}/products/{shut['id']}", json={"status": "closed"}, headers=tokens["admin"]
    )
    assert r.status_code == 200, r.text

    # The fee is changed and the old date left in place; the closed product's row is known.
    assert await errors({**fees, "Management Fee %": 2}, old) == [("E-224", 2)]
    assert await errors({**fees, "CREST Fee %": 1}, {**old, "End Date": date(2026, 6, 1)}) == [
        ("E-224", 2)
    ]
    assert await errors(
        {**fees, "Management Fee %": 101},
        {**fees, "End Date": date(2026, 3, 1)},
        {**old, "Start Date": date(2026, 5, 1)},
    ) == [("E-221", 4), ("E-222", 3), ("E-223", 2), ("E-224", 2), ("E-242", 2),
         ("E-242", 3)]  # fmt: skip

    # What the review accepts, the commit saves.
    later = {**fees, "Management Fee %": 2, "CREST Fee %": 1, "Effective From": date(2026, 7, 1)}
    good = later, {**old, "End Date": date(2026, 6, 1)}
    assert await errors(*good) == []
    _, done = await _commit(client, tokens, factory, files, filled(*good))
    assert done.status_code == 200, done.text
    # Now the terms from July are the current ones, not those they closed.
    assert await errors({**later, "Management Fee %": 3}) == [("E-224", 2)]


async def test_older_products_with_clashing_names(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    """Names saved before the portal refused a clash: the review and the commit pick one by the
    same rule, and a file as downloaded is not refused."""
    from app.models.account import Account
    from app.models.holder import Holder
    from app.models.product import ClientInvestment, FeeSchedule, Product
    from app.services.products import by_key

    tag = uuid.uuid4().hex[:6]
    names = (f"clash  fund {tag}", f"Clash Fund {tag}", f"CLASH FUND {tag}")
    cid, _ = _new_client(client, tokens)
    async with factory() as db:
        products = [
            Product(id=uuid.uuid4(), name=name, business_line="pms", product_type="pms",
                    created_at=datetime(2026, 1, day, tzinfo=UTC))
            for day, name in enumerate(names, 1)
        ]  # fmt: skip
        holder = Holder(id=uuid.uuid4(), client_id=uuid.UUID(cid), holder_code="H-C1",
                        name="Dummy", holder_type="individual")  # fmt: skip
        db.add_all([*products, holder])
        await db.flush()
        account = Account(id=uuid.uuid4(), client_id=uuid.UUID(cid), holder_id=holder.id,
                          account_code="ACC-C1", account_type="demat", provider="Test",
                          is_advised=True)  # fmt: skip
        db.add(account)
        await db.flush()
        day = date(2026, 4, 1)
        for product in products[1:]:
            held = ClientInvestment(
                id=uuid.uuid4(), account_id=account.id, product_id=product.id, start_date=day
            )
            fee = FeeSchedule(
                id=uuid.uuid4(), scope="client_investment", scope_id=held.id,
                fee_party="product_manager", management_fee_pct=1, effective_from=day,
            )  # fmt: skip
            db.add_all([held, fee])
        await db.commit()
        # The oldest has two spaces; of the other two, the older one.
        assert (await by_key(db))[f"clash fund {tag}"].name == names[1]

    data = _download(client, tokens, cid)
    assert load_workbook(BytesIO(data))["Products & Fees"]["B3"].value in names[1:]

    async def errors(data: bytes) -> list[tuple[str, int]]:
        uid = _send(client, tokens, data).json()["data"]["id"]
        await _process(factory, files, uid)
        found = _issues(client, tokens, uid)
        return [(i["code"], i["rowNumber"]) for i in found if i["level"] == "error"]

    assert await errors(data) == []
    # A change to either could be saved on the other one, so it is refused.
    for row in (2, 3):
        wb = load_workbook(BytesIO(data))
        _fill(wb, "Products & Fees", row, {"End Date": date(2026, 6, 1)})
        assert await errors(_bytes(wb)) == [("E-242", row)]
