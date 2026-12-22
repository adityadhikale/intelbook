# ruff: noqa: F811
"""Advisory content edited in the portal (PLAN.md §17). Synthetic data only."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _new_client,
    client,
    factory,
    files,
    fresh_schema,
    pytestmark,
    tokens,
    users,
)


def _version(client: TestClient, tokens: Tokens, cid: str) -> int:
    return int(
        client.get(f"{BASE}/clients/{cid}", headers=tokens["viewer"]).json()["data"]["dataVersion"]
    )


def _audit(rows: list[Any]) -> str:
    return " ".join(str(r) for r in rows)


async def test_notes_actions_and_requests_are_written_listed_edited_and_archived(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    cid, _ = _new_client(client, tokens)
    other, _ = _new_client(client, tokens)
    a, v = tokens["analyst"], tokens["viewer"]
    v0 = _version(client, tokens, cid)

    # A review note: Analyst writes, Viewer reads.
    r = client.post(f"{BASE}/clients/{cid}/review-notes", headers=v,
                    json={"theme": "Debt"})  # fmt: skip
    assert r.status_code == 403
    r = client.post(
        f"{BASE}/clients/{cid}/review-notes", headers=a,
        json={"theme": "  Rebalance debt  ", "observation": "Too much cash drag",
              "priority": "high", "meetingDate": "2026-12-01"},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    note = r.json()["data"]
    assert (
        note["theme"] == "Rebalance debt"
        and note["status"] == "open"
        and note["priority"] == "high"
    )
    assert note["meetingDate"] == "2026-12-01" and note["fromUpload"] is False
    assert _version(client, tokens, cid) == v0 + 1  # an in-portal edit moves the data version on
    listed = client.get(f"{BASE}/clients/{cid}/review-notes", headers=v).json()["data"]
    assert [n["id"] for n in listed] == [note["id"]]
    assert client.get(f"{BASE}/clients/{other}/review-notes", headers=v).json()["data"] == []
    # Another client's ID is not found, never updated.
    r = client.put(f"{BASE}/clients/{other}/review-notes/{note['id']}", headers=a,
                   json={"status": "closed", "reason": "Cross client"})  # fmt: skip
    assert r.status_code == 404

    # An update needs a reason; null clears an optional field; blank is refused for a required one.
    path = f"{BASE}/clients/{cid}/review-notes/{note['id']}"
    assert client.put(path, headers=a, json={"status": "discussed"}).status_code == 422
    r = client.put(
        path, headers=a, json={"status": "discussed", "priority": None, "reason": "Met today"}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["data"]["status"], r.json()["data"]["priority"]) == ("discussed", None)
    assert client.put(path, headers=a, json={"theme": "   ", "reason": "Blank"}).status_code == 400
    assert client.put(path, headers=a, json={"status": None, "reason": "Null"}).status_code == 400
    assert client.put(path, headers=a, json={"status": "bogus", "reason": "Bad"}).status_code == 422
    unchanged = _version(client, tokens, cid)
    r = client.put(path, headers=a, json={"status": "discussed", "reason": "Same again"})
    assert r.status_code == 200 and _version(client, tokens, cid) == unchanged  # nothing changed

    # An action: linked to the note, owned by a user, done sets the completion time.
    me = client.get(f"{BASE}/auth/me", headers=a).json()["data"]
    r = client.post(
        f"{BASE}/clients/{cid}/action-items", headers=a,
        json={"title": "Move 10 lakh to liquid fund", "reviewNoteId": note["id"],
              "ownerUserId": me["id"], "dueDate": "2026-12-20"},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    action = r.json()["data"]
    assert action["ownerName"] == me["fullName"] and action["status"] == "not_started"
    assert action["completedAt"] is None and action["reviewNoteId"] == note["id"]
    r = client.post(f"{BASE}/clients/{cid}/action-items", headers=a,
                    json={"title": "x", "reviewNoteId": str(uuid.uuid4())})  # fmt: skip
    assert r.status_code == 400
    note_elsewhere = client.post(f"{BASE}/clients/{other}/review-notes", headers=a,
                                 json={"theme": "Other client"}).json()["data"]  # fmt: skip
    r = client.post(f"{BASE}/clients/{cid}/action-items", headers=a,
                    json={"title": "x", "reviewNoteId": note_elsewhere["id"]})  # fmt: skip
    assert r.status_code == 400  # a note of another client
    apath = f"{BASE}/clients/{cid}/action-items/{action['id']}"
    r = client.put(apath, headers=a, json={"status": "done", "ownerText": "Outside CA",
                                           "ownerUserId": None, "reason": "Finished"})  # fmt: skip
    done = r.json()["data"]
    assert done["status"] == "done" and done["completedAt"] is not None
    assert done["ownerName"] == "Outside CA" and done["ownerUserId"] is None
    r = client.put(apath, headers=a, json={"status": "in_progress", "reason": "Reopened"})
    assert r.json()["data"]["completedAt"] is None

    # A data request: closing it dates it, reopening clears the date.
    r = client.post(f"{BASE}/clients/{cid}/data-requests", headers=a, json={"item": "Form 16"})
    assert r.status_code == 201, r.text
    req = r.json()["data"]
    rpath = f"{BASE}/clients/{cid}/data-requests/{req['id']}"
    closed = client.put(
        rpath, headers=a, json={"status": "received", "reason": "Client sent it"}
    ).json()["data"]
    assert closed["status"] == "received" and closed["resolvedOn"] is not None
    assert (
        client.put(rpath, headers=a, json={"status": "open", "reason": "Wrong file"}).json()[
            "data"
        ]["resolvedOn"]
        is None
    )

    # Reconciliation notes are internal: a Viewer cannot list, read or write them.
    for call in (
        lambda: client.get(f"{BASE}/clients/{cid}/reconciliation-notes", headers=v),
        lambda: client.post(f"{BASE}/clients/{cid}/reconciliation-notes", headers=v,
                            json={"topic": "t", "note": "secret"}),
    ):  # fmt: skip
        assert call().status_code == 403
    r = client.post(
        f"{BASE}/clients/{cid}/reconciliation-notes", headers=a,
        json={"topic": "Broker mismatch", "note": "SECRET-RECON-TEXT 12345",
              "resolvedOn": "2026-12-02"},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    recon = r.json()["data"]
    assert recon["resolvedOn"] == "2026-12-02" and recon["accountCode"] is None
    r = client.post(f"{BASE}/clients/{cid}/reconciliation-notes", headers=a,
                    json={"topic": "x", "note": "y", "accountId": str(uuid.uuid4())})  # fmt: skip
    assert r.status_code == 400
    path = f"{BASE}/clients/{cid}/reconciliation-notes/{recon['id']}"
    r = client.put(
        path, headers=a, json={"resolution": "SECRET-RESOLUTION", "reason": "Fixed at broker"}
    )
    assert r.json()["data"]["resolution"] == "SECRET-RESOLUTION"

    # Archiving a review note unlinks its actions; archived records leave the lists.
    r = client.request("DELETE", f"{BASE}/clients/{cid}/review-notes/{note['id']}", headers=v,
                       json={"reason": "No longer needed"})  # fmt: skip
    assert r.status_code == 403
    r = client.request("DELETE", f"{BASE}/clients/{cid}/review-notes/{note['id']}", headers=a,
                       json={"reason": "No longer needed"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert client.get(f"{BASE}/clients/{cid}/review-notes", headers=v).json()["data"] == []
    assert client.get(apath, headers=v).json()["data"]["reviewNoteId"] is None
    assert (
        client.get(f"{BASE}/clients/{cid}/review-notes/{note['id']}", headers=v).status_code == 404
    )
    assert (
        client.request("DELETE", path, headers=a, json={"reason": "Closed out"}).status_code == 200
    )
    assert client.request("DELETE", rpath, headers=a, json={"reason": "Dup"}).status_code == 200
    assert client.request("DELETE", rpath, headers=a, json={"reason": "Again"}).status_code == 404

    # Every change is audited with its reason, and no free text reaches the audit log.
    async with factory() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT event_type, entity_type, reason, before_state::text, after_state::text "
                    "FROM ib_audit_log WHERE client_id = :c AND entity_type IN "
                    "('review_note','action_item','data_request','reconciliation_note') ORDER BY id"
                ),
                {"c": cid},
            )
        ).all()
    kinds = {(r[0], r[1]) for r in rows}
    assert {("CREATE", "review_note"), ("UPDATE", "review_note"), ("DELETE", "review_note"),
            ("UPDATE", "action_item"), ("DELETE", "reconciliation_note")} <= kinds  # fmt: skip
    assert "Met today" in {r[2] for r in rows}
    blob = _audit(rows)
    for secret in ("SECRET-RECON-TEXT", "SECRET-RESOLUTION", "Too much cash drag"):
        assert secret not in blob


async def test_allocation_plans_have_versions_and_are_archived_with_a_reason(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    cid, _ = _new_client(client, tokens)
    other, _ = _new_client(client, tokens)
    a, v = tokens["analyst"], tokens["viewer"]
    base = f"{BASE}/clients/{cid}/allocation-plans"
    lines = [
        {"assetClass": "equity", "targetPct": "60"},
        {"assetClass": "bond", "targetAmountInr": "2500000", "expectedReturnPct": "7.5",
         "lineType": "new_money"},
    ]  # fmt: skip
    assert client.post(base, headers=v, json={"planName": "P", "planDate": "2026-12-01",
                                              "lines": lines}).status_code == 403  # fmt: skip
    v0 = _version(client, tokens, cid)
    r = client.post(base, headers=a, json={"planName": "  FY27  Plan ", "planDate": "2026-12-01",
                                           "notes": "Draft view", "lines": lines})  # fmt: skip
    assert r.status_code == 201, r.text
    plan = r.json()["data"]
    assert (
        plan["planName"] == "FY27 Plan" and plan["versionNum"] == 1 and plan["status"] == "active"
    )
    assert [x["assetClass"] for x in plan["lines"]] == ["equity", "bond"]
    assert plan["lines"][1]["targetAmountInr"] == "2500000.0000"
    assert _version(client, tokens, cid) == v0 + 1

    # The same name and date (any case or spacing) is one plan: edit it instead.
    r = client.post(
        base, headers=a, json={"planName": "fy27 plan", "planDate": "2026-12-01", "lines": lines}
    )
    assert r.status_code == 409
    # Bad lines are refused with a clear message.
    bad: list[dict[str, Any]] = [
        {"assetClass": "equity"},  # no target
        {"assetClass": "nonsense", "targetPct": "5"},
        {"targetPct": "5"},  # neither product nor asset class
        {"assetClass": "equity", "productId": str(uuid.uuid4()), "targetPct": "5"},  # both
        {"assetClass": "equity", "targetPct": "5000"},
        {"assetClass": "equity", "targetPct": "-1"},
        {"assetClass": "equity", "targetPct": "5", "holderId": str(uuid.uuid4())},
        {"assetClass": "equity", "targetPct": "5", "accountId": str(uuid.uuid4())},
    ]  # fmt: skip
    for line in bad:
        r = client.post(
            base, headers=a, json={"planName": "Bad", "planDate": "2026-12-02", "lines": [line]}
        )
        assert r.status_code == 400, (line, r.text)
    assert client.post(base, headers=a, json={"planName": "Bad", "planDate": "2026-12-02",
                                              "lines": []}).status_code == 422  # fmt: skip

    # Notes and status edit in place (same version); the reason is required.
    path = f"{base}/{plan['id']}"
    assert client.put(path, headers=a, json={"notes": "n"}).status_code == 422
    r = client.put(
        path, headers=a, json={"status": "draft", "notes": "Revised wording", "reason": "Wording"}
    )
    same = r.json()["data"]
    assert (same["id"], same["versionNum"], same["status"], same["notes"]) == (
        plan["id"], 1, "draft", "Revised wording",
    )  # fmt: skip
    # Sending the same lines changes nothing; changed lines make version 2 and supersede 1.
    before = _version(client, tokens, cid)
    r = client.put(path, headers=a, json={"lines": lines, "reason": "No real change"})
    assert r.json()["data"]["id"] == plan["id"] and _version(client, tokens, cid) == before
    changed = [{"assetClass": "equity", "targetPct": "55"}, lines[1]]
    r = client.put(
        path, headers=a, json={"lines": changed, "status": "active", "reason": "Cut equity"}
    )
    assert r.status_code == 200, r.text
    v2 = r.json()["data"]
    assert v2["versionNum"] == 2 and v2["id"] != plan["id"] and v2["status"] == "active"
    assert v2["notes"] == "Revised wording" and v2["lines"][0]["targetPct"] == "55.000000"
    live = client.get(base, headers=v).json()["data"]
    assert [p["id"] for p in live] == [v2["id"]]
    history = client.get(base, params={"includeSuperseded": "true"}, headers=v).json()["data"]
    assert [(p["versionNum"], p["status"]) for p in history] == [(2, "active"), (1, "superseded")]
    assert (
        client.put(path, headers=a, json={"notes": "n", "reason": "Old version"}).status_code == 409
    )
    assert (
        client.get(f"{BASE}/clients/{other}/allocation-plans/{v2['id']}", headers=v).status_code
        == 404
    )

    # Archiving the live version removes it from the list; a new plan of that name can start again.
    p2 = f"{base}/{v2['id']}"
    assert client.request("DELETE", p2, headers=v, json={"reason": "Dropped"}).status_code == 403
    assert client.request("DELETE", p2, headers=a, json={"reason": "Dropped"}).status_code == 200
    assert client.get(base, headers=v).json()["data"] == []
    assert client.get(p2, headers=v).status_code == 404
    r = client.post(
        base, headers=a, json={"planName": "FY27 Plan", "planDate": "2026-12-01", "lines": lines}
    )
    assert r.status_code == 201 and r.json()["data"]["versionNum"] == 3

    async with factory() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT event_type, reason, after_state::text FROM ib_audit_log "
                    "WHERE client_id = :c AND entity_type = 'allocation_plan' ORDER BY id"
                ),
                {"c": cid},
            )
        ).all()
    assert [r[0] for r in rows] == ["CREATE", "UPDATE", "UPDATE", "DELETE", "CREATE"]
    assert "Revised wording" not in _audit(rows)  # the plan's notes never reach the audit log


async def test_review_fixes_reasons_derived_dates_and_unlinked_actions(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    cid, _ = _new_client(client, tokens)
    a = tokens["analyst"]
    base = f"{BASE}/clients/{cid}"
    note = client.post(f"{base}/review-notes", headers=a, json={"theme": "T"}).json()["data"]

    # A reason of spaces is refused on every update and archive.
    r = client.put(f"{base}/review-notes/{note['id']}", headers=a,
                   json={"status": "closed", "reason": "     "})  # fmt: skip
    assert r.status_code == 422
    r = client.request("DELETE", f"{base}/review-notes/{note['id']}", headers=a,
                       json={"reason": "   "})  # fmt: skip
    assert r.status_code == 422

    # Sending the status an item already has changes nothing: same dates, no new data version.
    body = {"title": "Do it", "reviewNoteId": note["id"]}
    action = client.post(f"{base}/action-items", headers=a, json=body).json()["data"]
    path = f"{base}/action-items/{action['id']}"
    done = client.put(path, headers=a, json={"status": "done", "reason": "Finished"}).json()["data"]
    version = _version(client, tokens, cid)
    again = client.put(path, headers=a, json={"status": "done", "reason": "Again"}).json()["data"]
    assert again["completedAt"] == done["completedAt"] and _version(client, tokens, cid) == version
    req = client.post(f"{base}/data-requests", headers=a, json={"item": "PAN"}).json()["data"]
    rpath = f"{base}/data-requests/{req['id']}"
    got = client.put(rpath, headers=a,
                     json={"status": "received", "resolvedOn": "2026-11-05", "reason": "Dated"}
                     ).json()["data"]  # fmt: skip
    assert got["resolvedOn"] == "2026-11-05"
    kept = client.put(rpath, headers=a, json={"status": "received", "reason": "Again"}).json()[
        "data"
    ]
    assert kept["resolvedOn"] == "2026-11-05"
    closed = client.put(rpath, headers=a, json={"status": "closed", "reason": "Filed"}).json()[
        "data"
    ]
    assert closed["resolvedOn"] == "2026-11-05"  # received -> closed keeps the first date

    # Archiving a note audits the actions it unlinks; a reconciliation topic is not copied.
    recon = client.post(f"{base}/reconciliation-notes", headers=a,
                        json={"topic": "SECRET-TOPIC", "note": "n"}).json()["data"]  # fmt: skip
    assert client.request("DELETE", f"{base}/reconciliation-notes/{recon['id']}", headers=a,
                          json={"reason": "Done"}).status_code == 200  # fmt: skip
    assert client.request("DELETE", f"{base}/review-notes/{note['id']}", headers=a,
                          json={"reason": "Obsolete"}).status_code == 200  # fmt: skip
    async with factory() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT event_type, entity_type, reason FROM ib_audit_log "
                    "WHERE client_id = :c ORDER BY id"
                ),
                {"c": cid},
            )
        ).all()
        blob = (
            await db.execute(
                text(
                    "SELECT string_agg(coalesce(before_state::text, '') "
                    "|| coalesce(after_state::text, ''), ' ') "
                    "FROM ib_audit_log WHERE client_id = :c"
                ),
                {"c": cid},
            )
        ).scalar_one()
    assert ("UPDATE", "action_item", "Obsolete") in {tuple(r) for r in rows}
    assert "SECRET-TOPIC" not in blob


async def test_a_plan_pointing_at_an_archived_account_can_still_have_its_notes_edited(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    cid, _ = _new_client(client, tokens)
    a = tokens["analyst"]
    holder = client.post(f"{BASE}/clients/{cid}/holders", headers=a,
                         json={"holderCode": "H-1", "name": "Dummy One",
                               "holderType": "individual"}).json()["data"]  # fmt: skip
    acct = client.post(f"{BASE}/clients/{cid}/accounts", headers=a,
                       json={"accountCode": "DUM-DMT-1", "holderId": holder["id"],
                             "accountType": "demat", "provider": "Dummy Broker",
                             "isAdvised": True}).json()["data"]  # fmt: skip
    lines = [{"assetClass": "equity", "targetPct": "50", "accountId": acct["id"]}]
    plan = client.post(f"{BASE}/clients/{cid}/allocation-plans", headers=a,
                       json={"planName": "P", "planDate": "2026-12-01", "lines": lines}
                       ).json()["data"]  # fmt: skip
    async with factory() as db:  # the account is archived after the plan was made
        await db.execute(
            text("UPDATE ib_accounts SET is_deleted = true WHERE id = :i"), {"i": acct["id"]}
        )
        await db.commit()
    path = f"{BASE}/clients/{cid}/allocation-plans/{plan['id']}"
    r = client.put(path, headers=a, json={"notes": "Still editable", "lines": lines,
                                          "reason": "Wording"})  # fmt: skip
    assert r.status_code == 200 and r.json()["data"]["notes"] == "Still editable"
    # Changing the lines checks them again, so the archived account is refused.
    changed = [{"assetClass": "equity", "targetPct": "40", "accountId": acct["id"]}]
    r = client.put(path, headers=a, json={"lines": changed, "reason": "Cut"})
    assert r.status_code == 400
