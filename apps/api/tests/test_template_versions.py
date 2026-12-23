"""Admin -> Template versions (PLAN.md M11, §9.7) against a real database. Synthetic data only."""

from __future__ import annotations

import copy
import json
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.services import template_versions as service
from app.template.spec import TemplateSpecError, load_spec, parse_spec
from tests.conftest import make_settings
from tests.db_support import requires_db
from tests.test_upload_advisory import _download, _new_client
from tests.test_upload_apply import _bytes, _clear_warnings, _fill, _instrument, _valid_isin
from tests.test_uploads import (  # noqa: F401
    BASE,
    Tokens,
    _send,
    client,
    factory,
    files,
    fresh_schema,
    owner,
    tokens,
    users,
)

pytestmark = requires_db

URL = f"{BASE}/template/versions"
ROW = "SELECT * FROM ib_template_versions WHERE version_code = $1"


def _raw() -> dict[str, Any]:
    path = get_settings().template_spec_dir / "IB-T1.0.json"
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return raw


def _sheet(raw: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in raw["sheets"] if s["name"] == name)
    return found


def _column(header: str, key: str, **more: Any) -> dict[str, Any]:
    return {"header": header, "key": key, "type": "text", "maps_to": "later", **more}


def _next(version: str, **columns: dict[str, Any]) -> dict[str, Any]:
    """IB-T1.0 with new columns: `Equity=_column(...)`."""
    raw = _raw()
    raw["version"] = version
    for sheet, column in columns.items():
        _sheet(raw, sheet)["columns"].append(column)
    return raw


def _by_version(r: Any) -> dict[str, dict[str, Any]]:
    assert r.status_code in (200, 201), r.text
    return {v["version"]: v for v in r.json()["data"]}


async def _process(factory: Any, files: Any, uid: str) -> None:  # noqa: F811
    """As the worker does it: with the versions accepted now."""
    from app.services.upload_processing import process_upload
    from app.storage.file_store import LocalFileStore

    async with factory() as db:
        specs = await service.accepted_specs(db, get_settings().template_spec_dir)
    await process_upload(factory, LocalFileStore(files, "x" * 32), specs, uuid.UUID(uid))


# --- The compatibility rules (no database) ---------------------------------------------------


def _break(raw: dict[str, Any], how: str) -> None:
    holders, equity = _sheet(raw, "Holders"), _sheet(raw, "Equity")
    if how == "column removed":
        equity["columns"].pop()
    elif how == "column renamed":
        holders["columns"][1]["header"] = "Name of Holder"
    elif how == "column in the middle":
        holders["columns"].insert(2, _column("Middle", "middle"))
    elif how == "now optional":
        holders["columns"][1]["required"] = False
    elif how == "new required column":
        holders["columns"].append(_column("City", "city", required=True))
    elif how == "key with a meaning":
        holders["columns"].append(_column("ISIN", "isin"))
    elif how == "row limit":
        raw["max_data_rows"] = 10
    elif how == "list changed":
        raw["lists"]["holder_types"]["values"].pop()
    elif how == "labels crossed":
        values = [{"label": "A", "value": "b"}, {"label": "B", "value": "a"}]
        raw["lists"]["crossed"] = {"source": "enum", "strict": True, "values": values}
    elif how == "labels alike":
        values = [{"label": "Gold", "value": "x"}, {"label": "gold", "value": "y"}]
        raw["lists"]["alike"] = {"source": "enum", "strict": True, "values": values}
    elif how == "sheet renamed":
        _sheet(raw, "Action Plan")["name"] = "Actions"


@pytest.mark.parametrize(
    ("how", "part"),
    [
        ("column removed", "must stay as it is"),
        ("column renamed", "'Holder Name' must stay"),
        ("column in the middle", "must stay as it is"),
        ("now optional", "'Holder Name' must stay"),
        ("new required column", "must be optional"),
        ("key with a meaning", "already has a meaning"),
        ("row limit", "row limit"),
        ("list changed", "List holder_types"),
        ("labels crossed", "New list crossed"),
        ("labels alike", "New list alike"),
        ("sheet renamed", "sheets, their names"),
    ],
)
def test_a_change_that_is_not_compatible_is_found(how: str, part: str) -> None:
    old = load_spec(get_settings().template_spec_dir).spec
    raw = _raw()
    _break(raw, how)
    found = service.problems(parse_spec(json.dumps(raw).encode()).spec, old)
    assert any(part in p for p in found), found


def test_new_optional_columns_help_text_and_lists_are_compatible() -> None:
    old = load_spec(get_settings().template_spec_dir).spec
    raw = _next("IB-T1.1", Holders=_column("City", "city", list="cities"))
    raw["lists"]["cities"] = {
        "source": "enum", "strict": False, "values": [{"label": "Pune", "value": "pune"}],
    }  # fmt: skip
    _sheet(raw, "Holders")["columns"][0]["rule"] = "Clearer help"
    assert service.problems(parse_spec(json.dumps(raw).encode()).spec, old) == []


# --- With the database -----------------------------------------------------------------------


def test_only_an_admin_manages_versions(client: TestClient, tokens: Tokens) -> None:  # noqa: F811
    for role in ("analyst", "viewer"):
        assert client.get(URL, headers=tokens[role]).status_code == 403
        r = client.post(URL, json={"spec": {}}, headers=tokens[role])
        assert r.status_code == 403
        r = client.put(f"{URL}/{uuid.uuid4()}", json={}, headers=tokens[role])
        assert r.status_code == 403


def test_the_release_version_is_there_and_current(client: TestClient, tokens: Tokens) -> None:  # noqa: F811
    found = _by_version(client.get(URL, headers=tokens["admin"]))
    assert list(found) == ["IB-T1.0"]
    first = found["IB-T1.0"]
    assert first["isCurrent"] and first["acceptedForUpload"] and first["fromRelease"]
    assert first["createdByName"] is None and first["newColumns"] == []
    assert first["checksum"] == load_spec(get_settings().template_spec_dir).checksum


async def test_the_release_copy_follows_its_file_until_it_is_signed_off(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession],  # noqa: F811
    owner: asyncpg.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:  # fmt: skip
    client.get(URL, headers=tokens["admin"])
    raw = _raw()
    raw["title"] = "A clearer title"
    (tmp_path / "IB-T1.0.json").write_text(json.dumps(raw), encoding="utf-8")
    before = await owner.fetchrow(ROW, "IB-T1.0")
    assert before
    with monkeypatch.context() as m:
        m.setattr(service, "SIGNED_OFF", frozenset({"IB-T1.0"}))
        async with factory() as db:
            await service.current_spec(db, tmp_path)
        locked = await owner.fetchrow(ROW, "IB-T1.0")
        assert locked and locked["spec_checksum"] == before["spec_checksum"]
    async with factory() as db:
        assert (await service.current_spec(db, tmp_path)).spec.title == "A clearer title"
    # The file changes again while the program runs: the text and its checksum stay together.
    raw["title"] = "Changed again"
    (tmp_path / "IB-T1.0.json").write_text(json.dumps(raw), encoding="utf-8")
    async with factory() as db:
        fresh = await service.current_spec(db, tmp_path)
    stored = await owner.fetchrow(ROW, "IB-T1.0")
    assert stored and fresh.spec.title == "Changed again"
    assert parse_spec(stored["sheet_definitions"]).checksum == stored["spec_checksum"]
    async with factory() as db:  # back to the repo's file for the tests after this one
        again = await service.current_spec(db, get_settings().template_spec_dir)
    assert again.checksum == before["spec_checksum"]
    after = await owner.fetchrow(ROW, "IB-T1.0")
    assert after and after["id"] == before["id"] and after["is_current"]


def test_a_spec_that_cannot_be_used_is_refused(client: TestClient, tokens: Tokens) -> None:  # noqa: F811
    missing = _next("IB-T1.1")
    _sheet(missing, "Holders")["columns"].pop()
    for spec, part in [
        ({}, "Field required"),
        ({**_raw(), "version": "1.1"}, "version"),
        ({**_raw(), "title": "a\u0000b", "version": "IB-T1.1"}, "not a valid template spec"),
        (_next("IB-T2.0"), "breaking"),
        (missing, "must stay as it is"),
    ]:
        r = client.post(URL, json={"spec": spec}, headers=tokens["admin"])
        assert r.status_code == 422, r.text
        assert any(part in e["detail"] for e in r.json()["errors"]), r.text
    r = client.post(URL, json={"spec": _raw()}, headers=tokens["admin"])
    assert r.status_code == 409 and "already exists" in r.json()["message"]
    assert list(_by_version(client.get(URL, headers=tokens["admin"]))) == ["IB-T1.0"]


async def test_a_new_version_from_adding_it_to_no_longer_accepting_the_old_one(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,  # noqa: F811
    owner: asyncpg.Connection,  # noqa: F811
) -> None:  # fmt: skip
    admin = tokens["admin"]
    cid, _ = _new_client(client, tokens)
    other, _ = _new_client(client, tokens)  # its own client, so the commit below is not in its way
    old_file = _download(client, tokens, other)

    spec = _next(
        "IB-T1.1",
        Holders=_column("City", "city"),
        Equity=_column("Broker Note", "broker_note"),
    )
    r = client.post(URL, json={"spec": copy.deepcopy(spec)}, headers=admin)
    assert r.status_code == 201, r.text
    found = _by_version(r)
    assert list(found) == ["IB-T1.1", "IB-T1.0"]
    new, old = found["IB-T1.1"], found["IB-T1.0"]
    assert not new["isCurrent"] and new["acceptedForUpload"] and not new["fromRelease"]
    assert new["newColumns"] == [
        {"sheet": "Holders", "header": "City", "kept": False},
        {"sheet": "Equity", "header": "Broker Note", "kept": True},
    ]
    same = load_workbook(BytesIO(_download(client, tokens, cid)))
    assert same["_meta"]["B2"].value == "IB-T1.0"  # not current yet

    r = client.put(f"{URL}/{new['id']}", json={"isCurrent": True}, headers=admin)
    found = _by_version(r)
    assert found["IB-T1.1"]["isCurrent"] and found["IB-T1.1"]["activatedAt"]
    assert not found["IB-T1.0"]["isCurrent"] and found["IB-T1.0"]["acceptedForUpload"]
    r = client.put(f"{URL}/{new['id']}", json={"acceptedForUpload": False}, headers=admin)
    assert r.status_code == 409  # the current one is always accepted

    # A file made with the new version: the column nothing saves is named, and shows no change.
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    assert wb["_meta"]["B2"].value == "IB-T1.1"
    _fill(wb, "Holders", 2, {
        "Holder Code": "NEW", "Holder Name": "Dummy New", "Holder Type": "individual",
        "City": "Pune",
    })  # fmt: skip
    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    issues = await owner.fetch(
        "SELECT code, message FROM ib_upload_issues WHERE upload_id = $1", uuid.UUID(uid)
    )
    assert any(i["code"] == "W-110" and "City" in i["message"] for i in issues), issues
    staged = await owner.fetchval(
        "SELECT new_values::text FROM ib_upload_changes WHERE upload_id = $1 "
        "AND sheet_name = 'Holders'", uuid.UUID(uid),
    )  # fmt: skip
    assert staged and "Pune" not in staged
    await _clear_warnings(client, tokens, uid)
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text

    # The old version is still read, until it stops being accepted: also after the review.
    wb = load_workbook(BytesIO(old_file))
    _fill(wb, "Allocation Plan", 2, {
        "Plan Name": "FY27", "Plan Date": date(2026, 12, 1),
        "Product / Asset Class": "equity", "Target %": 60,
    })  # fmt: skip
    uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
    await _process(factory, files, uid)
    await _clear_warnings(client, tokens, uid)
    r = client.put(f"{URL}/{old['id']}", json={"acceptedForUpload": False}, headers=admin)
    assert not _by_version(r)["IB-T1.0"]["acceptedForUpload"]
    r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
    assert r.status_code == 409 and "IB-T1.0 is not supported" in r.json()["message"], r.text
    async with factory() as db:
        load = await service.accepted_specs(db, get_settings().template_spec_dir)
    with pytest.raises(TemplateSpecError):
        load("IB-T1.0")

    # Making the old one current again accepts it again.
    r = client.put(f"{URL}/{old['id']}", json={"isCurrent": True}, headers=admin)
    found = _by_version(r)
    assert found["IB-T1.0"]["isCurrent"] and found["IB-T1.0"]["acceptedForUpload"]
    # Saving what is already so writes nothing.
    client.put(f"{URL}/{old['id']}", json={"isCurrent": True}, headers=admin)
    rows = await owner.fetch(
        "SELECT before_state::text AS b, after_state::text AS a FROM ib_audit_log "
        "WHERE event_type = 'TEMPLATE_VERSION_CHANGE' ORDER BY id"
    )
    assert len(rows) == 4
    assert rows[0]["b"] is None and json.loads(rows[1]["b"])["replaces"] == "IB-T1.0"

    # The next one is compared with the newest version, not the current one.
    r = client.post(URL, json={"spec": _next("IB-T1.2")}, headers=admin)
    assert r.status_code == 422 and "'City' must stay" in r.text


async def test_a_value_in_a_new_holdings_column_is_kept_and_an_older_file_does_not_erase_it(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,  # noqa: F811
    owner: asyncpg.Connection,  # noqa: F811
) -> None:  # fmt: skip
    admin = tokens["admin"]
    spec = _next(
        "IB-T1.1", Holders=_column("City", "city"), Equity=_column("Broker Note", "broker_note")
    )
    r = client.post(URL, json={"spec": spec}, headers=admin)
    assert r.status_code in (201, 409), r.text  # the test above may have added it
    ids = {v: d["id"] for v, d in _by_version(client.get(URL, headers=admin)).items()}

    def use(version: str) -> Any:
        r = client.put(f"{URL}/{ids[version]}", json={"isCurrent": True}, headers=admin)
        assert r.status_code == 200, r.text
        r = client.get(f"{BASE}/clients/{cid}/template?mode=current", headers=tokens["analyst"])
        assert r.status_code == 200, r.text
        wb = load_workbook(BytesIO(r.content))
        assert wb["_meta"]["B2"].value == version
        return wb

    async def commit(wb: Any) -> None:
        uid = _send(client, tokens, _bytes(wb)).json()["data"]["id"]
        await _process(factory, files, uid)
        await _clear_warnings(client, tokens, uid)
        r = client.post(f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"])
        assert r.status_code == 200, r.text

    async def held() -> tuple[int, Any]:
        row = await owner.fetchrow(
            "SELECT s.version_num, l.extra::text AS extra FROM ib_snapshots s "
            "JOIN ib_holding_lines l ON l.snapshot_id = s.id "
            "JOIN ib_accounts a ON a.id = s.account_id "
            "WHERE a.client_id = $1 AND s.status = 'current'", uuid.UUID(cid),
        )  # fmt: skip
        assert row
        return row["version_num"], (json.loads(row["extra"] or "null") or {}).get("broker_note")

    tag = uuid.uuid4().hex[:8]
    stock = _instrument(client, tokens, name=f"Note Stock {tag} Ltd", isin=_valid_isin(tag))
    cid, _ = _new_client(client, tokens)
    wb = use("IB-T1.0")
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-B1", "Holder Name": "Dummy Holder", "Holder Type": "individual",
    })  # fmt: skip
    _fill(wb, "Accounts", 2, {
        "Account Code": "ACC-B1", "Holder Code": "H-B1", "Account Type": "demat",
        "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": "Y", "Status": "active",
    })  # fmt: skip
    ws = wb["Equity"]
    ws["A2"], ws["B2"], ws["C2"] = "ACC-B1", date(2026, 12, 1), stock["name"]
    ws["D2"], ws["F2"], ws["G2"], ws["I2"], ws["K2"] = stock["isin"], "Y", 10, 1000, 1200
    await commit(wb)
    assert await held() == (1, None)

    wb = use("IB-T1.1")  # only the new column is filled in
    _fill(wb, "Equity", 2, {"Broker Note": "Call first"})
    await commit(wb)
    assert await held() == (2, "Call first")

    wb = use("IB-T1.0")  # an older file knows nothing of the column
    wb["Equity"]["K2"] = 1300
    await commit(wb)
    assert await held() == (3, "Call first")

    wb = use("IB-T1.1")
    column = next(c.column for c in wb["Equity"][1] if c.value == "Broker Note")
    assert wb["Equity"].cell(2, column).value == "Call first"
    wb["Equity"].cell(2, column).value = None  # cleared in a file that has the column
    await commit(wb)
    assert await held() == (4, None)
    use("IB-T1.0")


async def test_an_upload_fails_visibly_when_the_specs_are_missing(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any,  # noqa: F811
    tmp_path: Path,
) -> None:  # fmt: skip
    from app.worker.handlers import build_handlers

    cid, _ = _new_client(client, tokens)
    uid = _send(client, tokens, _download(client, tokens, cid)).json()["data"]["id"]
    settings = make_settings(tmp_path, local_file_root=files, template_spec_dir=tmp_path)
    await build_handlers(settings)["process_upload"](factory, {"upload_id": uid})
    r = client.get(f"{BASE}/uploads/{uid}", headers=tokens["analyst"])
    assert r.json()["data"]["status"] == "failed"  # so it can be run again or discarded


def test_an_unknown_version_is_not_found(client: TestClient, tokens: Tokens) -> None:  # noqa: F811
    r = client.put(f"{URL}/{uuid.uuid4()}", json={"isCurrent": True}, headers=tokens["admin"])
    assert r.status_code == 404
    r = client.put(f"{URL}/{uuid.uuid4()}", json={"isCurrent": False}, headers=tokens["admin"])
    assert r.status_code == 422
