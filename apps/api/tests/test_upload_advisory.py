# ruff: noqa: F811
"""Committing the advisory sheets (PLAN.md §9.6, §10.7, §11.5). Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.test_upload_apply import _bytes, _commit, _fill
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _download,
    _issues,
    _new_client,
    _process,
    _send,
    client,
    factory,
    files,
    fresh_schema,
    pytestmark,
    tokens,
    users,
)


def _ids(wb: Any, sheet: str) -> list[str]:
    ws = wb[sheet]
    return [str(ws.cell(r, 1).value) for r in range(2, 12) if ws.cell(r, 1).value]


async def test_advisory_sheets_round_trip_through_a_commit(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from app.models.advisory import (
        ActionItem,
        AllocationPlan,
        AllocationPlanLine,
        DataRequest,
        ReconciliationNote,
        ReviewNote,
    )

    tag = uuid.uuid4().hex[:6]
    product = client.post(
        f"{BASE}/products",
        json={"name": f"Plan Fund {tag}", "businessLine": "pms", "productType": "pms"},
        headers=tokens["admin"],
    ).json()["data"]
    cid, _ = _new_client(client, tokens)
    client_id = uuid.UUID(cid)

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Review Notes", 2, {
        "Theme": f"Theme {tag}", "Priority": "high", "Status": "open",
        "What the Data Shows": "Concentrated", "Suggested Direction": "Trim",
    })  # fmt: skip
    _fill(wb, "Action Plan", 2, {
        "Action": f"Action {tag}", "Owner": "An External Advisor", "Priority": "medium",
        "Status": "not_started",
    })  # fmt: skip
    _fill(wb, "Data Requests", 2, {"Item": f"Item {tag}", "Status": "open"})
    _fill(wb, "Data Requests", 3, {"Item": f"Second {tag}", "Status": "open"})
    _fill(wb, "Notes & Reconciliation", 2, {"Topic": f"Topic {tag}", "Note": "Check folio"})
    _fill(wb, "Allocation Plan", 2, {
        "Plan Name": f"Plan {tag}", "Plan Date": date(2026, 12, 1),
        "Product / Asset Class": product["name"], "Target %": 60, "Expected Return %": 14,
        "Type": "new_money", "Status": "planned",
    })  # fmt: skip
    _fill(wb, "Allocation Plan", 3, {
        "Plan Name": f"Plan {tag}", "Plan Date": date(2026, 12, 1),
        "Product / Asset Class": "equity", "Target %": 40, "Target Amount (₹ Cr)": 2.5,
    })  # fmt: skip
    uid, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, (r.text, [i["message"] for i in _issues(client, tokens, uid)])

    async with factory() as db:
        review = (
            await db.execute(select(ReviewNote).where(ReviewNote.client_id == client_id))
        ).scalar_one()
        assert (review.priority, review.status, review.direction) == ("high", "open", "Trim")
        assert review.upload_id == uuid.UUID(uid)
        action = (
            await db.execute(select(ActionItem).where(ActionItem.client_id == client_id))
        ).scalar_one()
        assert action.owner_text == "An External Advisor" and action.owner_user_id is None
        requests = (
            (await db.execute(select(DataRequest).where(DataRequest.client_id == client_id)))
            .scalars()
            .all()
        )
        assert len(requests) == 2
        note = (
            await db.execute(
                select(ReconciliationNote).where(ReconciliationNote.client_id == client_id)
            )
        ).scalar_one()
        assert note.note == "Check folio"
        plan = (
            await db.execute(select(AllocationPlan).where(AllocationPlan.client_id == client_id))
        ).scalar_one()
        assert (plan.version_num, plan.status) == (1, "active")
        lines = (
            (
                await db.execute(
                    select(AllocationPlanLine).where(AllocationPlanLine.plan_id == plan.id)
                )
            )
            .scalars()
            .all()
        )
        by_target = {(ln.asset_class or "product"): ln for ln in lines}
        assert by_target["product"].product_id == uuid.UUID(product["id"])
        assert by_target["product"].target_pct == Decimal(60)
        assert by_target["equity"].target_amount_inr == Decimal(25_000_000)  # 2.5 crore

    # The same data comes back with its IDs in a pre-filled file.
    wb2 = load_workbook(BytesIO(_download(client, tokens, cid)))
    assert len(_ids(wb2, "Review Notes")) == 1 and len(_ids(wb2, "Data Requests")) == 2
    review_id = _ids(wb2, "Review Notes")[0]
    assert wb2["Allocation Plan"]["A3"].value is not None  # both lines of the plan

    # Update the review, link the action to it, drop one data request, change a plan line.
    _fill(wb2, "Review Notes", 2, {"Status": "discussed"})
    _fill(wb2, "Action Plan", 2, {"Linked Review ID": review_id, "Status": "in_progress"})
    ws = wb2["Data Requests"]
    for c in range(1, ws.max_column + 1):
        ws.cell(3, c).value = None  # the second request is not in the file any more
    _fill(wb2, "Allocation Plan", 3, {"Target %": 40, "Target Amount (₹ Cr)": 3})
    uid2 = _send(client, tokens, _bytes(wb2)).json()["data"]["id"]
    await _process(factory, files, uid2)
    rows = client.get(
        f"{BASE}/uploads/{uid2}/changes",
        params={"sheet": "Data Requests"},
        headers=tokens["analyst"],
    ).json()["data"]
    missing = next(c for c in rows if c["changeType"] == "missing")
    done = client.post(
        f"{BASE}/uploads/{uid2}/missing/{missing['id']}", json={"apply": True},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert done.status_code == 200  # an Analyst may archive an advisory item
    plans = client.get(
        f"{BASE}/uploads/{uid2}/changes", params={"sheet": "Allocation Plan"},
        headers=tokens["analyst"],
    ).json()["data"]  # fmt: skip
    assert [p["changeType"] for p in plans] == ["updated"]
    from tests.test_uploads import _clear_warnings

    await _clear_warnings(client, tokens, uid2)
    r = client.post(f"{BASE}/uploads/{uid2}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text

    async with factory() as db:
        review = (
            await db.execute(select(ReviewNote).where(ReviewNote.client_id == client_id))
        ).scalar_one()
        assert review.status == "discussed" and review.priority == "high"  # blank = unchanged
        action = (
            await db.execute(select(ActionItem).where(ActionItem.client_id == client_id))
        ).scalar_one()
        assert str(action.review_note_id) == review_id and action.status == "in_progress"
        live = (
            (
                await db.execute(
                    select(DataRequest).where(
                        DataRequest.client_id == client_id, DataRequest.is_deleted.is_(False)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(live) == 1  # one archived, not removed
        plans_db = (
            (
                await db.execute(
                    select(AllocationPlan)
                    .where(AllocationPlan.client_id == client_id)
                    .order_by(AllocationPlan.version_num)
                )
            )
            .scalars()
            .all()
        )
        assert [(p.version_num, p.status) for p in plans_db] == [(1, "superseded"), (2, "active")]

    # An ID that is not this client's is an error and blocks the commit.
    wb3 = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb3, "Review Notes", 2, {"ID": str(uuid.uuid4()), "Status": "closed"})
    uid3 = _send(client, tokens, _bytes(wb3)).json()["data"]["id"]
    await _process(factory, files, uid3)
    errors = [i for i in _issues(client, tokens, uid3) if i["code"] == "E-250"]
    assert errors and errors[0]["sheetName"] == "Review Notes"
    assert (
        client.post(f"{BASE}/uploads/{uid3}/commit", headers=tokens["analyst"]).status_code == 409
    )


async def test_archiving_a_review_note_unlinks_its_actions_and_ids_match_in_any_format(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from app.models.advisory import ActionItem, ReviewNote
    from tests.test_uploads import _clear_warnings

    cid, _ = _new_client(client, tokens)
    client_id = uuid.UUID(cid)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Review Notes", 2, {"Theme": "Linked theme", "Status": "open"})
    _fill(wb, "Action Plan", 2, {"Action": "Linked action", "Status": "not_started"})
    uid, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    review_id = _ids(wb, "Review Notes")[0]
    _fill(wb, "Action Plan", 2, {"Linked Review ID": review_id.upper()})
    # The note's ID pasted without hyphens and in capitals is still that note: unchanged.
    wb["Review Notes"].cell(2, 1).value = review_id.replace("-", "").upper()
    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    notes = client.get(
        f"{BASE}/uploads/{uid}/changes", params={"sheet": "Review Notes"}, headers=tokens["analyst"]
    ).json()["data"]
    assert [c["changeType"] for c in notes] == ["unchanged"]
    await _clear_warnings(client, tokens, uid)
    assert client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"]).status_code == 200

    # The note leaves the file and is ticked: it is archived and the action no longer links to it.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Review Notes"]
    for c in range(1, ws.max_column + 1):
        ws.cell(2, c).value = None
    _fill(wb, "Review Notes", 3, {"Theme": "Another theme", "Status": "open"})  # sheet not empty
    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    rows = client.get(
        f"{BASE}/uploads/{uid}/changes", params={"sheet": "Review Notes"}, headers=tokens["analyst"]
    ).json()["data"]
    missing = next(c for c in rows if c["changeType"] == "missing")
    client.post(
        f"{BASE}/uploads/{uid}/missing/{missing['id']}", json={"apply": True},
        headers=tokens["analyst"],
    )  # fmt: skip
    await _clear_warnings(client, tokens, uid)
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    async with factory() as db:
        note = (
            await db.execute(
                select(ReviewNote).where(
                    ReviewNote.client_id == client_id, ReviewNote.theme == "Linked theme"
                )
            )
        ).scalar_one()
        action = (
            await db.execute(select(ActionItem).where(ActionItem.client_id == client_id))
        ).scalar_one()
        assert note.is_deleted is True and action.review_note_id is None

    # The next download goes back up with no E-250 for the unlinked action.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    assert not [i for i in _issues(client, tokens, uid) if i["code"] == "E-250"]


async def test_a_plan_with_the_name_and_date_of_an_archived_one_is_its_next_version(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    plans = f"{BASE}/clients/{cid}/allocation-plans"
    # A cell is read as FY27TM: still the same plan.
    body = {"planName": "FY27\u2122", "planDate": "2026-12-01",
            "lines": [{"assetClass": "equity", "targetPct": "60"}]}  # fmt: skip
    old = client.post(plans, json=body, headers=tokens["analyst"]).json()["data"]["id"]
    r = client.request("DELETE", f"{plans}/{old}", json={"reason": "Not needed"},
                       headers=tokens["analyst"])  # fmt: skip
    assert r.status_code == 200, r.text

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Allocation Plan", 2, {
        "Plan Name": "FY27\u2122", "Plan Date": date(2026, 12, 1),
        "Product / Asset Class": "equity", "Target %": 70,
    })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    live = client.get(plans, headers=tokens["analyst"]).json()["data"]
    assert [(p["versionNum"], p["status"]) for p in live] == [(2, "active")]
    assert client.get(f"{plans}/{old}", headers=tokens["analyst"]).status_code == 404
