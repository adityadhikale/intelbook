"""Staging the sheets that are not holdings (PLAN.md §10.7, §11.5). Pure tests, synthetic data."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from app.template.reader import ReadResult, read_workbook
from app.template.sheetdiff import StagedRow, stage_sheets
from app.template.writer import TemplateRequest, write_template
from tests.test_template_validate import account, base, holder, loader, put


@pytest.fixture(scope="module")
def blank() -> bytes:
    return write_template(loader("IB-T1.0"), TemplateRequest(client_code="CCL-000001"))


def read(blank: bytes, change: Any) -> ReadResult:
    wb = load_workbook(BytesIO(blank))
    client = wb["Client"]
    client["B3"], client["B4"], client["B9"] = "Test Client", "family", "active"
    change(wb)
    out = BytesIO()
    wb.save(out)
    return read_workbook(out.getvalue(), loader)


def stage(
    blank: bytes, change: Any, held: dict[str, list[dict[str, Any]]] | None = None
) -> dict[tuple[str, str], StagedRow]:
    rows = stage_sheets(read(blank, change), held or {})
    return {(r.sheet, r.natural_key): r for r in rows}


HOLDER = {"holder_code": "H1", "name": "Test Holder", "holder_type": "individual"}
ACCOUNT = {
    "account_code": "A1", "holder_code": "H1", "account_type": "demat", "provider": "Test Broker",
    "currency": "INR", "is_advised": True, "status": "active",
}  # fmt: skip


def test_new_rows_are_added(blank: bytes) -> None:
    got = stage(blank, base)
    assert got[("Holders", "h1")].change_type == "added"
    assert got[("Accounts", "a1")].change_type == "added"
    assert got[("Client", "ccl-000001")].change_type in ("added", "updated", "unchanged")


def test_the_same_row_is_unchanged_and_a_changed_field_is_updated(blank: bytes) -> None:
    got = stage(blank, base, {"Holders": [HOLDER], "Accounts": [ACCOUNT]})
    assert got[("Holders", "h1")].change_type == "unchanged"
    assert got[("Accounts", "a1")].change_type == "unchanged"

    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Accounts", 2, provider="Other Broker")

    got = stage(blank, change, {"Holders": [HOLDER], "Accounts": [ACCOUNT]})
    updated = got[("Accounts", "a1")]
    assert updated.change_type == "updated" and updated.changed_fields == ["provider"]
    assert updated.old_values is not None and updated.old_values["provider"] == "Test Broker"
    assert updated.new_values is not None and updated.new_values["_record"] == "A1"
    assert updated.new_values is not None and updated.new_values["provider"] == "Other Broker"


def test_case_and_spaces_do_not_make_a_change(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        put(wb, "Holders", 2, name="  Test   Holder ")
        account(wb, 2)

    got = stage(blank, change, {"Holders": [HOLDER], "Accounts": [ACCOUNT]})
    assert got[("Holders", "h1")].change_type == "unchanged"


def test_a_blank_cell_changes_nothing(blank: bytes) -> None:
    held = {"Holders": [{**HOLDER, "relation": "Self"}], "Accounts": [ACCOUNT]}
    got = stage(blank, base, held)  # the file leaves Relation blank
    assert got[("Holders", "h1")].change_type == "unchanged"


def test_a_pan_is_never_kept_whole(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, pan="ABCDE1234F")
        account(wb, 2)

    got = stage(
        blank, change, {"Holders": [{**HOLDER, "pan": "XXXXXX234F"}], "Accounts": [ACCOUNT]}
    )
    row = got[("Holders", "h1")]
    assert row.change_type == "unchanged"
    assert "ABCDE" not in str(row.new_values) + str(row.old_values)

    other = {**HOLDER, "pan": "XXXXXX999Z"}
    assert stage(blank, change, {"Holders": [other]})[("Holders", "h1")].changed_fields == ["pan"]


def test_rows_not_in_the_file_are_missing_only_where_that_makes_sense(blank: bytes) -> None:
    held = {
        "Holders": [HOLDER, {**HOLDER, "holder_code": "H9", "name": "Gone"}],
        "Accounts": [
            ACCOUNT,
            {**ACCOUNT, "account_code": "A9"},
            {**ACCOUNT, "account_code": "A8", "status": "closed"},  # already closed
        ],
        "Cash Flows": [
            {"account_code": "A1", "date": date(2026, 1, 5), "flow_type": "deposit",
             "amount": Decimal(5), "currency": "INR"},
        ],
    }  # fmt: skip
    got = stage(blank, base, held)
    assert got[("Holders", "h9")].change_type == "missing" and got[("Holders", "h9")].row is None
    assert got[("Accounts", "a9")].change_type == "missing"
    assert ("Accounts", "a8") not in got  # not asked about again
    assert not any(k[0] == "Cash Flows" for k in got)  # history is never "missing"


def test_an_empty_sheet_or_one_with_an_error_calls_nothing_missing(blank: bytes) -> None:
    held = {"Holders": [HOLDER], "Accounts": [ACCOUNT]}
    assert [k for k in stage(blank, lambda wb: None, held) if k[0] in ("Holders", "Accounts")] == []

    def broken(wb: Workbook) -> None:
        holder(wb, 2)
        put(wb, "Holders", 3, holder_code="H2")  # no name: an error on the row
        account(wb, 2)

    got = stage(blank, broken, {"Holders": [HOLDER, {**HOLDER, "holder_code": "H2"}]})
    assert got[("Holders", "h1")].change_type == "unchanged"
    assert ("Holders", "h2") not in got  # the bad row is not staged, and not called missing


def test_products_pms_and_cash_flows_are_keyed(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Cash Flows", 2, account_code="A1", date=date(2026, 12, 2), flow_type="deposit",
            amount=100, currency="INR")  # fmt: skip
        put(
            wb,
            "Cash Flows",
            3,
            account_code="A1",
            date=date(2026, 12, 2),
            flow_type="deposit",
            amount=100,
            currency="INR",
        )  # the same record twice: the first one is used
        put(wb, "PMS Summary", 2, account_code="A1", as_of_date=date(2026, 12, 1), product="X",
            total_value=500)  # fmt: skip

    flow = {"account_code": "A1", "date": date(2026, 12, 2), "flow_type": "deposit",
            "amount": Decimal("100.0000"), "currency": "INR"}  # fmt: skip
    got = stage(blank, change, {"Cash Flows": [flow], "Holders": [HOLDER], "Accounts": [ACCOUNT]})
    flows = [r for k, r in got.items() if k[0] == "Cash Flows"]
    assert sorted(r.change_type for r in flows) == [
        "added",
        "unchanged",
    ]  # 100 = 100.0000; a repeat is a new flow
    (pms,) = [r for k, r in got.items() if k[0] == "PMS Summary"]
    assert pms.change_type == "added" and pms.natural_key == "a1|2026-12-01"


def test_a_change_of_case_is_a_change_but_a_key_in_another_case_is_the_same_record(
    blank: bytes,
) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, code="h1")
        put(wb, "Holders", 2, name="TEST HOLDER")
        account(wb, 2)

    got = stage(blank, change, {"Holders": [HOLDER], "Accounts": [ACCOUNT]})
    row = got[("Holders", "h1")]
    assert row.change_type == "updated" and row.changed_fields == ["name"]


def test_two_equal_cash_flows_are_two_records_and_amounts_are_compared_as_stored(
    blank: bytes,
) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for r in (2, 3):
            put(wb, "Cash Flows", r, account_code="A1", date=date(2026, 12, 2),
                flow_type="deposit", amount=Decimal("1234.56789"), currency="INR")  # fmt: skip

    flow = {"account_code": "A1", "date": date(2026, 12, 2), "flow_type": "deposit",
            "amount": Decimal("1234.5679"), "currency": "INR"}  # fmt: skip
    got = stage(blank, change, {"Cash Flows": [flow]})
    kinds = sorted(r.change_type for k, r in got.items() if k[0] == "Cash Flows")
    assert kinds == ["added", "unchanged"]  # one is held, the second is new


def test_a_bad_key_does_not_make_the_stored_record_look_missing(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        put(wb, "Accounts", 2, account_code="not a code!", holder_code="H1", account_type="demat",
            provider="X", currency="INR", is_advised="Y", status="active")  # fmt: skip

    got = stage(blank, change, {"Holders": [HOLDER], "Accounts": [ACCOUNT]})
    assert not any(r.change_type == "missing" for r in got.values())


def test_a_name_that_excel_reads_differently_is_still_the_same_record(blank: bytes) -> None:
    """A cell is read with its signs made plain (TM for \u2122), so the stored name is too."""
    day = date(2026, 4, 1)

    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Products & Fees", 2, account_code="A1", product="Alpha\u2122 Fund",
            start_date=day, effective_from=day)  # fmt: skip

    held = {"account_code": "A1", "product": "Alpha\u2122 Fund", "start_date": day,
            "effective_from": day}  # fmt: skip
    rows = stage_sheets(read(blank, change), {"Products & Fees": [held]})
    assert [r.change_type for r in rows if r.sheet == "Products & Fees"] == ["unchanged"]
