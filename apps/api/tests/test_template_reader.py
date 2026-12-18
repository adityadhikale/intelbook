# ruff: noqa: RUF001
"""The upload reader (PLAN.md §10.2 steps 4 and 7, §11.1, §11.2)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from app.core.config import get_settings
from app.template.normalise import CellError, clean_text, parse_date, parse_number
from app.template.reader import ReadResult, read_workbook
from app.template.spec import LoadedSpec, TemplateSpecError, load_spec
from app.template.writer import TemplateRequest, write_template

SPEC_DIR: Path = get_settings().template_spec_dir


def loader(version: str) -> LoadedSpec:
    return load_spec(SPEC_DIR, version)


@pytest.fixture(scope="module")
def blank() -> bytes:
    return write_template(loader("IB-T1.0"), TemplateRequest(client_code="CCL-000001"))


def edited(data: bytes, change) -> bytes:  # type: ignore[no-untyped-def]
    """Open the workbook, let `change(wb)` edit it, save. (Protection does not stop openpyxl.)"""
    wb = load_workbook(BytesIO(data))
    change(wb)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def codes(result: ReadResult) -> list[str]:
    return [i.code for i in result.issues]


# --- cell clean-up --------------------------------------------------------------------------


def test_numbers_accept_indian_and_western_grouping_brackets_and_marks() -> None:
    assert parse_number("1,23,456.78") == Decimal("123456.78")
    assert parse_number("1,234,567.78") == Decimal("1234567.78")
    assert parse_number("(1,234)") == Decimal("-1234")
    assert parse_number("₹ 5,000") == Decimal("5000")
    assert parse_number("-") is None
    assert parse_number("  ") is None
    assert parse_number(12) == Decimal("12")
    assert parse_number("12.5%", percent=True) == Decimal("12.5")
    # A cell formatted as % holds a fraction: 0.125 is 12.5 percent.
    assert parse_number(0.125, percent=True, percent_format=True) == Decimal("12.5")
    assert parse_number(0.5, percent=True) == Decimal("0.5")
    for bad in ("abc", "1.2.3", "12 lakh", True):
        with pytest.raises(CellError):
            parse_number(bad)


def test_dates_accept_excel_dates_serials_and_three_text_forms() -> None:
    assert parse_date(date(2026, 3, 31)) == date(2026, 3, 31)
    assert parse_date(46112) == date(2026, 3, 31)
    for text in ("31-Mar-2026", "31/03/2026", "2026-03-31"):
        assert parse_date(text) == date(2026, 3, 31)
    assert parse_date("  ") is None
    for bad in ("31 March", "13/13/2026", 5):
        with pytest.raises(CellError):
            parse_date(bad)


def test_text_is_trimmed_collapsed_and_normalised() -> None:
    assert clean_text("  A   B C ") == "A B C"
    assert clean_text("ＡＢ") == "AB"  # full-width letters
    assert clean_text("   ") is None
    assert clean_text(12345.0) == "12345"


# --- structure ------------------------------------------------------------------------------


def test_a_blank_template_reads_cleanly(blank: bytes) -> None:
    result = read_workbook(blank, loader)
    assert result.structure_ok
    # Only the Client sheet's required fields are empty in a blank file.
    assert {(i.code, i.sheet) for i in result.errors} == {("E-201", "Client")}
    assert result.meta["template_version"] == "IB-T1.0"
    assert result.meta["client_code"] == "CCL-000001"
    assert result.row_count == 0


def test_not_an_xlsx_is_refused() -> None:
    assert codes(read_workbook(b"not a workbook", loader)) == ["E-001"]


def test_an_unknown_template_version_is_e101(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        wb["_meta"]["B2"] = "IB-T9.9"

    result = read_workbook(edited(blank, change), loader)
    assert codes(result) == ["E-101"] and not result.structure_ok
    assert "IB-T9.9" in result.issues[0].message


def test_a_workbook_without_meta_is_e101() -> None:
    wb = Workbook()
    out = BytesIO()
    wb.save(out)
    assert codes(read_workbook(out.getvalue(), loader)) == ["E-101"]


def test_a_missing_sheet_is_e102(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        del wb["Holders"]

    result = read_workbook(edited(blank, change), loader)
    assert ("E-102", "Holders") in [(i.code, i.sheet) for i in result.issues]
    assert "Sheet 'Holders' is missing." in [i.message for i in result.issues]


def test_a_renamed_or_moved_column_is_e103_and_extra_columns_w110(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        ws = wb["Holders"]
        ws["B1"] = "Full legal name"
        ws["Z1"] = "My own column"

    result = read_workbook(edited(blank, change), loader)
    e103 = [i for i in result.issues if i.code == "E-103"]
    assert [i.column for i in e103] == ["Holder Name"] and e103[0].sheet == "Holders"
    assert "W-110" not in codes(result)  # not reported while the headers are wrong

    def extra(wb: Workbook) -> None:
        wb["Holders"]["Z1"] = "My own column"

    again = read_workbook(edited(blank, extra), loader)
    w110 = [i for i in again.issues if i.code == "W-110"]
    assert len(w110) == 1 and "My own column" in w110[0].message and w110[0].level == "warning"
    assert again.structure_ok


# --- rows -----------------------------------------------------------------------------------


def fill_holder(wb: Workbook, row: int, **values: object) -> None:
    ws = wb["Holders"]
    cells = {"code": "A", "name": "B", "type": "C", "dob": "F"}
    for key, value in values.items():
        ws[f"{cells[key]}{row}"] = value


def test_rows_are_read_and_normalised(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        fill_holder(
            wb, 2, code=" sh-01 ", name="  Shah   Family ", type="Individual", dob="31/03/1980"
        )
        fill_holder(wb, 4, code="SH-02", name="Second", type="HUF")  # a blank row between

    result = read_workbook(edited(blank, change), loader)
    rows = result.sheets["Holders"]
    assert [r.number for r in rows] == [2, 4]
    assert rows[0].values["holder_code"] == "SH-01"
    assert rows[0].values["name"] == "Shah Family"
    assert rows[0].values["holder_type"] == "individual"  # the stored value, not the label
    assert rows[0].values["date_of_birth"] == date(1980, 3, 31)
    assert result.row_count == 2


def test_field_errors_name_the_sheet_row_and_column(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        fill_holder(wb, 2, code="sh-01", name="A", type="Martian", dob="not a date")
        fill_holder(wb, 3, code="x", name=None, type="Individual")
        wb["Accounts"]["A2"] = "ACC-1"
        wb["Accounts"]["B2"] = "SH-01"
        wb["Equity"]["A2"] = "ACC-1"
        wb["Equity"]["B2"] = "=1+1"  # a formula is never evaluated: no cached value, so blank
        wb["Equity"]["C2"] = "#REF!"

    result = read_workbook(edited(blank, change), loader)
    by_code = {}
    for issue in result.issues:
        by_code.setdefault(issue.code, []).append(issue)
    assert by_code["E-204"][0].message.startswith(
        "Holders row 2 col C: 'Martian' is not a valid option."
    )
    assert (
        by_code["E-203"][0].message
        == "Holders row 2 col F: invalid date 'not a date'. Use DD-MMM-YYYY."
    )
    assert any(i.row == 3 and i.column == "Holder Name" for i in by_code["E-201"])
    assert any(i.row == 3 and i.column == "Holder Code" for i in by_code["E-213"])
    assert any(i.sheet == "Equity" and "#REF!" in i.message for i in by_code["E-205"])


def test_the_row_limit_is_enforced_per_sheet(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        ws = wb["Holders"]
        for row in range(2, 8):
            ws[f"A{row}"] = f"H-{row}"

    spec = loader("IB-T1.0")
    small = spec.model_copy(update={"spec": spec.spec.model_copy(update={"max_data_rows": 3})})
    result = read_workbook(edited(blank, change), lambda _v: small)
    assert "E-002" in codes(result)


def test_a_spec_loader_that_fails_is_e101(blank: bytes) -> None:
    def broken(version: str) -> LoadedSpec:
        raise TemplateSpecError(version)

    assert codes(read_workbook(blank, broken)) == ["E-101"]


def test_a_percent_typed_as_text_is_not_scaled_by_the_cell_format() -> None:
    assert parse_number("0.5", percent=True, percent_format=True) == Decimal("0.5")
    assert parse_number(0.5, percent=True, percent_format=True) == Decimal("50")


def test_long_cell_text_is_cut_in_messages_and_a_crowded_row_reports_each_cell_once(
    blank: bytes,
) -> None:
    def change(wb: Workbook) -> None:
        ws = wb["Holders"]
        ws["A2"] = "H-1"
        ws["B2"] = "Name"
        ws["C2"] = "Z" * 5000  # not a valid option
        ws["F2"] = "x" * 5000  # not a date
        for col in "DEG":
            ws[f"{col}2"] = "ok"
        wb["Cash Flows"]["A2"] = "A" * 40  # many required cells fail on this row

    result = read_workbook(edited(blank, change), loader)
    assert all(len(i.message) < 400 for i in result.issues)
    flows = [i for i in result.issues if i.sheet == "Cash Flows" and i.row == 2]
    cells = [i.column for i in flows if i.code in ("E-201", "E-213", "E-204")]
    assert len(cells) == len(set(cells))
