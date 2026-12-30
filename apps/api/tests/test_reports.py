# ruff: noqa: F811
"""Client reports: asking, making, the archive and the download (PLAN.md M10, §17.2).
Synthetic data only."""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import reports
from app.services.daily_values import recompute
from app.services.portfolio import today_ist
from app.storage.file_store import FileStoreError, LocalFileStore
from app.worker.handlers import build_handlers
from tests.conftest import make_settings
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
    owner,
    pytestmark,
    tokens,
    users,
)

DAY = date(2026, 12, 1)
ALL = ["cover", "summary", "allocation", "holdings", "returns", "views", "actions", "plan_actual",
       "data_requests", "memo", "disclaimer"]  # fmt: skip
# Typed into the fields a report must never show.
SECRETS = ("ABCPE1234F", "1234F", "SECRETNOTE", "SECRETSOURCE", "SECRETREASON", "SECRETRECON",
           "SECRETREF")  # fmt: skip


def _ask(client: TestClient, tokens: Tokens, cid: str, who: str = "viewer", **body: Any) -> Any:
    body.setdefault("formats", ["pdf"])
    return client.post(f"{BASE}/clients/{cid}/reports", json=body, headers=tokens[who])


def _file(client: TestClient, tokens: Tokens, rid: str) -> bytes:
    r = client.get(f"{BASE}/reports/{rid}/download", headers=tokens["viewer"])
    assert r.status_code == 200, r.text
    link = r.json()["data"]
    assert "Dummy" not in link["url"]  # no client name in a link
    got = client.get(link["url"])  # the link alone is enough
    assert got.status_code == 200 and link["filename"] in got.headers["content-disposition"]
    return got.content


def _words(content: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(BytesIO(content)).pages)


def _cells(content: bytes) -> dict[str, list[Any]]:
    wb = load_workbook(BytesIO(content))
    return {ws.title: [c.value for r in ws.iter_rows() for c in r if c.value is not None]
            for ws in wb}  # fmt: skip


async def test_a_report_from_request_to_download(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,
    owner: Any, tmp_path: Path, users: Any,
) -> None:  # fmt: skip
    tag = uuid.uuid4().hex[:6]
    a = _instrument(client, tokens, name=f"Report Alpha {tag} Ltd",
                    isin=_valid_isin(uuid.uuid4().hex[:8]))  # fmt: skip
    b = _instrument(client, tokens, name=f"Report Beta {tag} Ltd",
                    isin=_valid_isin(uuid.uuid4().hex[:8]))  # fmt: skip
    cid, code = _new_client(client, tokens)
    r = _ask(client, tokens, cid)
    assert r.status_code == 409 and "no holdings" in r.json()["message"]

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-1", "Holder Name": "Report Holder", "Holder Type": "individual",
        "PAN": "ABCPE1234F", "Notes": "SECRETNOTE holder",
    })  # fmt: skip
    for row, (acc, advised) in enumerate([("ACC-1", "Y"), ("ACC-2", "N"), ("ACC-3", "Y")], 2):
        _fill(wb, "Accounts", row, {
            "Account Code": acc, "Holder Code": "H-1", "Account Type": "demat",
            "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": advised,
            "Status": "active", "Sleeve": "Core", "Notes": "SECRETNOTE account",
        })  # fmt: skip
    lines = [("ACC-1", a, 1000, 1200, "Hold"), ("ACC-2", b, 1000, 500, None)]
    for row, (acc, ins, invested, value, view) in enumerate(lines, 2):
        _fill(wb, "Equity", row, {
            "Account Code": acc, "As-of Date": DAY, "Instrument Name": ins["name"],
            "ISIN": ins["isin"], "Listed (Y/N)": "Y", "Quantity": 10,
            "Avg Cost (₹)": invested / 10, "Invested (₹)": invested, "Current Value (₹)": value,
            "CREST View": view, "Source": "SECRETSOURCE", "Notes": "SECRETNOTE line",
        })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    analyst = await owner.fetchrow("SELECT id, full_name FROM ib_users WHERE email = $1",
                                   users["analyst"].email)  # fmt: skip
    await owner.execute("UPDATE ib_users SET full_name = 'SECRETNOTE Person' WHERE id = $1",
                        analyst["id"])  # fmt: skip
    await owner.execute(
        "UPDATE ib_accounts SET external_ref = 'SECRETREF' WHERE client_id = $1", uuid.UUID(cid)
    )
    await owner.execute(
        "UPDATE ib_client_views SET rationale = 'SECRETREASON' WHERE client_id = $1",
        uuid.UUID(cid),
    )
    for path, body in (
        (
            "review-notes",
            {
                "theme": "Too much in one stock",
                "observation": "Half in Alpha",
                "direction": "Trim slowly",
            },
        ),
        ("action-items", {"title": "Sell some Alpha", "ownerUserId": str(analyst["id"])}),
        # The user's name typed as text, whole and in part, and someone who is no user.
        ("action-items", {"title": "Typed whole", "ownerText": " secretnote  PERSON"}),
        ("action-items", {"title": "Typed in part", "ownerText": "SECRETNOTE"}),
        ("action-items", {"title": "Client side", "ownerText": "The accountant"}),
        ("data-requests", {"item": "Latest bank statement"}),
        (
            "allocation-plans",
            {
                "planName": "Plan for the family",
                "planDate": "2026-11-20",
                "notes": "SECRETNOTE plan",
                "lines": [
                    {
                        "assetClass": "equity",
                        "targetAmountInr": "1000",
                        "lineType": "new_money",
                        "expectedReturnPct": "77.7",
                        "notes": "SECRETNOTE plan line",
                    }
                ],
            },
        ),
        (
            "allocation-plans",
            {
                "planName": "Not yet",
                "planDate": "2026-12-20",
                "lines": [{"assetClass": "bond", "targetPct": "10"}],
            },
        ),
        ("reconciliation-notes", {"topic": "SECRETRECON", "note": "SECRETRECON"}),
    ):
        r = client.post(f"{BASE}/clients/{cid}/{path}", json=body, headers=tokens["analyst"])
        assert r.status_code == 201, f"{path}: {r.text}"

    # Asking: a Viewer may; the date is the newest holdings', the sections the usual ones.
    r = _ask(client, tokens, cid, formats=["pdf", "xlsx"])
    assert r.status_code == 202, r.text
    pdf, xlsx = r.json()["data"]
    assert (pdf["format"], xlsx["format"]) == ("pdf", "xlsx")
    assert pdf["reportDate"] == "2026-12-01" and pdf["status"] == "queued"
    assert pdf["sections"] == ["cover", "summary", "allocation", "holdings", "disclaimer"]
    url = f"{BASE}/reports/{pdf['id']}/download"
    assert client.get(url, headers=tokens["viewer"]).status_code == 409  # not ready
    jobs = await owner.fetch(
        "SELECT payload::text AS p FROM ib_jobs WHERE job_type = 'generate_report'"
    )
    assert {pdf["id"], xlsx["id"]} <= {j["p"].split('"')[3] for j in jobs}

    # The worker makes it, once.
    settings = make_settings(tmp_path, local_file_root=files)
    generate = build_handlers(settings)["generate_report"]
    for item in (pdf, xlsx, pdf):
        await generate(factory, {"report_id": item["id"]})
    done = client.get(f"{BASE}/reports/{pdf['id']}", headers=tokens["viewer"]).json()["data"]
    assert done["status"] == "ready" and done["isDraft"] is True and done["fileSize"] > 0
    row = await owner.fetchrow("SELECT * FROM ib_reports WHERE id = $1", uuid.UUID(pdf["id"]))
    assert row["storage_path"] == f"ib-reports/{code}/{today_ist().year}/{pdf['id']}.pdf"

    content = _file(client, tokens, pdf["id"])
    assert hashlib.sha256(content).hexdigest() == row["file_hash"]
    text = _words(content)
    v = client.get(f"{BASE}/clients/{cid}/valuation", params={"date": "2026-12-01"},
                   headers=tokens["viewer"]).json()["data"]["advised"]  # fmt: skip
    assert (v["value"], v["returnOnCostPct"]) == ("1200.0000", "20.00")  # as on the client page
    assert "1,200" in text and "20.00%" in text and a["name"] in text.replace("\n", " ")
    # What was left out is said, not shown.
    assert b["name"] not in text.replace("\n", " ")
    assert "Holdings outside CREST advice are not part of this report." in text
    assert "No holdings are recorded by this date for: ACC-3." in text.replace("\n", " ")
    sheets = _cells(_file(client, tokens, xlsx["id"]))
    assert list(sheets) == ["Cover", "Summary", "Allocation", "Holdings", "Disclaimer"]
    assert sheets["Summary"].count(1200) == 3  # the figure, the account and the total

    # Returns that are still being worked out stop the report rather than show a part of them.
    (soon,) = _ask(client, tokens, cid, sections=["returns"]).json()["data"]
    await generate(factory, {"report_id": soon["id"]})
    seen = client.get(f"{BASE}/reports/{soon['id']}", headers=tokens["viewer"]).json()["data"]
    assert seen["status"] == "failed" and "still being worked out" in seen["failureDetail"]
    await owner.execute("DELETE FROM ib_reports WHERE id = $1", uuid.UUID(soon["id"]))
    await recompute(factory, uuid.UUID(cid))
    await owner.execute("UPDATE ib_jobs SET status = 'done' WHERE job_type = "
                        "'recompute_client' AND payload->>'client_id' = $1", cid)  # fmt: skip

    # Every section: the optional ones appear, and still nothing internal.
    r = _ask(client, tokens, cid, formats=["pdf", "xlsx"], sections=ALL, reportDate="2026-12-02")
    pdf, xlsx = r.json()["data"]
    for item in (pdf, xlsx):
        await generate(factory, {"report_id": item["id"]})
    full = _words(_file(client, tokens, pdf["id"])).replace("\n", " ")
    book = str(_cells(_file(client, tokens, xlsx["id"])))
    for words in ("Too much in one stock", "Half in Alpha", "Trim slowly", "Sell some Alpha",
                  "Latest bank statement", "Hold", "Plan for the family", "Reached",
                  b["name"], "as of 02-Dec-2026"):  # fmt: skip
        assert words in full and words in book, words
    assert full.count("Owner: CREST") == 2 and full.count("Owner:") == 3  # no user's name
    assert "Owner: The accountant" in full
    assert "are not part of this report" not in full
    # A plan dated after the report is not shown, nor what a line is expected to return.
    assert "Not yet" not in full + book and "77.7" not in full + book
    for secret in SECRETS:
        assert secret not in full + book + text + str(sheets), secret

    # The archive.
    listed = client.get(f"{BASE}/clients/{cid}/reports", headers=tokens["viewer"]).json()
    assert listed["meta"]["total"] == 4 and listed["data"][0]["reportDate"] == "2026-12-02"
    query = {"client_id": cid, "format": "xlsx", "status": "ready", "date_to": "2026-12-01"}
    some = client.get(f"{BASE}/reports", params=query, headers=tokens["viewer"]).json()
    assert [x["format"] for x in some["data"]] == ["xlsx"] and some["meta"]["total"] == 1

    trail = await owner.fetch(
        "SELECT event_type, user_id FROM ib_audit_log WHERE entity_id = $1 ORDER BY id",
        uuid.UUID(pdf["id"]),
    )
    assert [t["event_type"] for t in trail] == ["CREATE", "REPORT_GENERATED", "REPORT_DOWNLOADED"]
    assert len({t["user_id"] for t in trail}) == 1  # the person who asked

    # Bad requests.
    later = (today_ist() + timedelta(days=1)).isoformat()
    assert _ask(client, tokens, cid, reportDate=later).status_code == 400
    assert _ask(client, tokens, cid, reportDate="2026-11-30").status_code == 409
    assert _ask(client, tokens, cid, sections=["reconciliation"]).status_code == 400
    assert _ask(client, tokens, cid, formats=[]).status_code == 422
    assert _ask(client, tokens, str(uuid.uuid4())).status_code == 404
    assert client.post(f"{BASE}/clients/{cid}/reports", json={}).status_code == 401

    # A file that cannot be stored: the report says it failed and leaks nothing about why.
    class Broken(LocalFileStore):
        async def put(self, path: str, data: bytes, content_type: str) -> str:
            raise FileStoreError("disk /srv/secret is full")

    (bad,) = _ask(client, tokens, cid).json()["data"]
    with pytest.raises(FileStoreError):  # the job is tried again
        await reports.generate(factory, Broken(files, "x" * 32), uuid.UUID(bad["id"]))
    await reports.fail_abandoned(factory)
    seen = client.get(f"{BASE}/reports/{bad['id']}", headers=tokens["viewer"]).json()["data"]
    assert seen["status"] == "generating"  # its job still has attempts left
    await owner.execute(
        "UPDATE ib_jobs SET status = 'failed' WHERE payload->>'report_id' = $1", bad["id"]
    )
    await reports.fail_abandoned(factory)
    seen = client.get(f"{BASE}/reports/{bad['id']}", headers=tokens["viewer"]).json()["data"]
    assert seen["status"] == "failed" and seen["failureDetail"] == reports.FAILED

    # Letters the PDF cannot show: the reason is said, and trying again would not help.
    await owner.execute("UPDATE ib_clients SET name = $2 WHERE id = $1", uuid.UUID(cid),
                        "\u0930\u093e\u092e")  # fmt: skip
    (hindi,) = _ask(client, tokens, cid).json()["data"]
    await generate(factory, {"report_id": hindi["id"]})
    seen = client.get(f"{BASE}/reports/{hindi['id']}", headers=tokens["viewer"]).json()["data"]
    assert seen["status"] == "failed" and "use the Excel report" in seen["failureDetail"]
    await owner.execute("UPDATE ib_clients SET name = 'Dummy' WHERE id = $1", uuid.UUID(cid))

    # Stopped after storing its file: the next attempt still finishes.
    (again,) = _ask(client, tokens, cid).json()["data"]
    store = LocalFileStore(files, "x" * 32)
    left = f"ib-reports/{code}/{today_ist().year}/{again['id']}.pdf"
    await store.put(left, b"half", "application/pdf")
    await generate(factory, {"report_id": again["id"]})
    assert _file(client, tokens, again["id"]).startswith(b"%PDF")

    # Accounts closed by the date hold nothing, so there is nothing to report.
    await owner.execute("UPDATE ib_accounts SET status = 'closed', closed_on = '2026-12-10' "
                        "WHERE client_id = $1",
                        uuid.UUID(cid))  # fmt: skip
    assert _ask(client, tokens, cid).status_code == 409
    assert _ask(client, tokens, cid, reportDate="2026-12-09").status_code == 202

    # An archived client's reports are out of reach.
    await owner.execute("UPDATE ib_clients SET is_deleted = true WHERE id = $1", uuid.UUID(cid))
    assert client.get(url, headers=tokens["viewer"]).status_code == 404
    assert client.get(f"{BASE}/reports", headers=tokens["viewer"]).json()["data"] == []


async def test_a_link_works_only_as_it_was_signed(client: TestClient, files: Any) -> None:
    store: Any = client.app.state.file_store  # type: ignore[attr-defined]
    path = f"ib-reports/CCL-000001/2026/{uuid.uuid4()}.pdf"
    await store.put(path, b"%PDF-", "application/pdf")
    url = await store.signed_url(path, 60, "CCL-000001.pdf")
    assert url.startswith(f"{BASE}/files/ib-reports/")
    assert client.get(url).content == b"%PDF-"
    for old, new in (
        ("CCL-000001.pdf", "other.pdf"), ("expires=", "expires=9"),
        ("CCL-000001/2026", "CCL-000002/2026"), ("sig=", "sig=\u00e9"),
    ):  # fmt: skip
        changed = url.replace(old, new)
        assert changed != url
        assert client.get(changed).status_code == 403
    assert client.get(await store.signed_url(path, -1)).status_code == 403  # over
    upload = f"ib-uploads/new/2026/{uuid.uuid4()}.xlsx"
    await store.put(upload, b"PK", "x")
    assert client.get(await store.signed_url(upload, 60)).status_code == 403  # reports only


def test_reports_are_limited_per_user(client: TestClient, tokens: Tokens) -> None:
    seen = {_ask(client, tokens, str(uuid.uuid4()), "admin").status_code for _ in range(20)}
    assert seen == {404}
    assert _ask(client, tokens, str(uuid.uuid4()), "admin").status_code == 429
