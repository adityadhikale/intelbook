# ruff: noqa: F811
"""The golden clients through the whole of IntelBook (PLAN.md §26.3): uploaded, decided, committed;
then the overview, the lines in the database and the reconciliation. Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import cli
from app.reconcile.compare import reconcile
from app.reconcile.sheets import expected_sheet, read_expected
from app.reconcile.sources import ReconcileError, from_database
from tests.conftest import make_settings
from tests.db_support import APP_URL
from tests.golden_files import NAMES, fill_expected, filled, golden
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _clear_warnings,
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


async def _load(
    client: TestClient, tokens: Tokens, factory: Any, files: Any, cells: dict[str, Any]
) -> tuple[str, str]:
    cid, code = _new_client(client, tokens)
    sent = _send(client, tokens, filled(_download(client, tokens, cid, "blank"), cells))
    assert sent.status_code == 201, sent.text
    uid = sent.json()["data"]["id"]
    await _process(factory, files, uid)
    assert [i for i in _issues(client, tokens, uid) if i["level"] == "error"] == []
    # Every instrument is new to IntelBook: the person creates it.
    changes = client.get(
        f"{BASE}/uploads/{uid}/changes", params={"page_size": 200}, headers=tokens["analyst"]
    ).json()["data"]
    lines = [c for c in changes if c["entityType"] == "holding_line"]
    for line in lines:
        if line["matchedInstrumentId"] is None or line["matchMethod"] == "fuzzy":
            r = client.post(
                f"{BASE}/uploads/{uid}/matches/{line['id']}", json={"action": "create"},
                headers=tokens["analyst"],
            )  # fmt: skip
            assert r.status_code == 200, r.text
    client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
    await _process(factory, files, uid)
    await _clear_warnings(client, tokens, uid)
    done = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert done.status_code == 200, done.text
    return cid, code


def _figures(view: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal]:
    """Of an account or sleeve: its advised and memo lines together."""
    parts = (view["advised"], view["memo"])
    return tuple(  # type: ignore[return-value]
        sum((Decimal(p[k]) for p in parts), Decimal(0))
        for k in ("invested", "value", "unrealisedPnl")
    )


def _want(row: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal]:
    return Decimal(row["invested"]), Decimal(row["value"]), Decimal(row["pnl"])


@pytest.mark.parametrize("name", NAMES)
async def test_a_golden_client_from_upload_to_reconciliation(
    client: TestClient,
    tokens: Tokens,
    factory: async_sessionmaker[AsyncSession],
    files: Any,
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if "PMS Summary" in golden(name)["cells"]:
        body = {"name": "Dummy PMS", "businessLine": "pms", "productType": "pms"}
        made = client.post(f"{BASE}/products", json=body, headers=tokens["admin"])
        assert made.status_code in (201, 409), made.text
    data = golden(name)
    want = data["expected"]
    cid, code = await _load(client, tokens, factory, files, data["cells"])

    # The overview.
    r = client.get(f"{BASE}/clients/{cid}/valuation", headers=tokens["viewer"])
    view = r.json()["data"]
    assert {a["accountCode"]: _figures(a) for a in view["accounts"]} == {
        c: _want(a) for c, a in want["accounts"].items()
    }
    assert {s["label"]: _figures(s) for s in view["bySleeve"]} == {
        s: _want(row) for s, row in want["sleeves"].items()
    }
    assert {a["accountCode"]: a["isAdvised"] for a in view["accounts"]} == {
        c: a["advised"] for c, a in want["accounts"].items()
    }
    for part in ("advised", "memo"):
        got = tuple(Decimal(view[part][k]) for k in ("invested", "value", "unrealisedPnl"))
        assert got == _want(want[part])

    # The reconciliation from the database, which cannot write.
    async with factory() as db:
        actual = await from_database(db, code.lower(), None)
        assert (await db.execute(text("SHOW transaction_read_only"))).scalar_one() == "on"
    assert len(actual.lines) == want["lines"]
    sheet = fill_expected(expected_sheet(actual), want)
    assert reconcile(actual, read_expected(sheet)).passed

    # A line added in the portal has no sheet: it still counts in the PMS tie-out.
    async with factory() as db:
        await db.execute(text("UPDATE ib_holding_lines SET source_sheet = NULL"))
        portal = await from_database(db, code, None)
        await db.rollback()
    assert reconcile(portal, read_expected(sheet)).passed

    # And as the command, which leaves the audit log and everything else alone.
    settings = make_settings(tmp_path, database_url=APP_URL)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    (tmp_path / "expected.xlsx").write_bytes(sheet)
    args = ["reconcile", "--client", code, "--expected", str(tmp_path / "expected.xlsx"),
            "--out", str(tmp_path / "report.xlsx")]  # fmt: skip
    assert await asyncio.to_thread(cli.main, args) == 0


async def test_an_unknown_client_is_said_plainly(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as db:
        with pytest.raises(ReconcileError, match="No client has this Client ID"):
            await from_database(db, f"CCL-{uuid.uuid4().int % 10**6:06d}9", None)
