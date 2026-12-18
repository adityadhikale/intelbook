"""The IB-T1.0 spec and the blank template (PLAN.md M3, §9). No database needed."""

from __future__ import annotations

import json
import re
import zipfile
from datetime import UTC, date, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app import cli
from app.template.docs import render_markdown
from app.template.spec import LoadedSpec, TemplateSpecError, load_spec, parse_spec
from app.template.writer import (
    REQUIRED_FILL,
    SYSTEM_FILL,
    TemplateRequest,
    set_text,
    template_filename,
    write_template,
)

REPO = Path(__file__).resolve().parents[3]
SPEC_DIR = REPO / "packages" / "template-spec" / "spec"
SPEC_FILE = SPEC_DIR / "IB-T1.0.json"
DOCS_FILE = REPO / "docs" / "template-spec.md"
NOW = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)

HOLDINGS_START = ["Account Code", "As-of Date"]
HOLDINGS_END = ["Advised (Y/N)", "Source", "Notes"]

# The headers of PLAN.md §9.3, in order. IB-T1.0 is frozen: a change here is a new version.
EXPECTED_HEADERS: dict[str, list[str]] = {
    "Client": [
        "Client ID",
        "Client Name",
        "Client Type",
        "Relationship Manager",
        "Risk Profile",
        "Default Benchmark",
        "Onboarding Date",
        "Status",
        "Notes",
    ],
    "Holders": [
        "Holder Code",
        "Holder Name",
        "Holder Type",
        "Relation",
        "PAN",
        "Date of Birth",
        "Tax Status",
        "Notes",
    ],
    "Accounts": [
        "Account Code",
        "Holder Code",
        "Account Label",
        "Account Type",
        "Provider",
        "External Ref",
        "Depository",
        "Currency",
        "Advised (Y/N)",
        "Product",
        "Sleeve",
        "Status",
        "Opened On",
        "Closed On",
        "Notes",
    ],
    "Equity": [
        *HOLDINGS_START,
        "Instrument Name",
        "ISIN",
        "NSE Symbol / BSE Code",
        "Listed (Y/N)",
        "Quantity",
        "Avg Cost (₹)",
        "Invested (₹)",
        "Current Price (₹)",
        "Current Value (₹)",
        "Sector",
        "CREST View",
        "1Y Return % (reported)",
        "P/E (reported)",
        *HOLDINGS_END,
    ],
    "Mutual Funds": [
        *HOLDINGS_START,
        "Scheme Name",
        "ISIN",
        "AMFI Code",
        "Plan",
        "Option",
        "Category",
        "Folio",
        "Units",
        "Invested (₹)",
        "NAV (₹)",
        "Current Value (₹)",
        "XIRR % (reported)",
        "Expense Ratio %",
        *HOLDINGS_END,
    ],
    "ETFs": [
        *HOLDINGS_START,
        "Symbol",
        "Instrument Name",
        "ISIN",
        "ETF Type",
        "Quantity",
        "Avg Cost (₹)",
        "LTP (₹)",
        "Invested (₹)",
        "Current Value (₹)",
        "Realised P&L (₹, reported)",
        *HOLDINGS_END,
    ],
    "REITs & InvITs": [
        *HOLDINGS_START,
        "Symbol",
        "Instrument Name",
        "ISIN",
        "Type",
        "Quantity",
        "Avg Cost (₹)",
        "LTP (₹)",
        "Invested (₹)",
        "Current Value (₹)",
        "Distribution per Unit, TTM (₹)",
        *HOLDINGS_END,
    ],
    "Global & Offshore": [
        *HOLDINGS_START,
        "Instrument Name",
        "ISIN / Ticker",
        "Type",
        "Quantity / Shares",
        "Avg Cost (native)",
        "Price / NAV (native)",
        "Invested (native)",
        "Current Value (native)",
        "Currency",
        "FX Rate to INR",
        "Subscription Date",
        *HOLDINGS_END,
    ],
    "Cash & Others": [
        *HOLDINGS_START,
        "Description",
        "Type",
        "Invested (₹)",
        "Current Value (₹)",
        "Currency",
        "Maturity Date",
        "Rate %",
        *HOLDINGS_END,
    ],
    "PMS Summary": [
        "Account Code",
        "As-of Date",
        "Product",
        "Equity Cost (₹)",
        "Equity Value (₹)",
        "Cash Balance (₹)",
        "Payables (₹)",
        "Total Portfolio Value (₹)",
        "Realised Gain (₹, reported)",
        "Income (₹, reported)",
        "Reported Return %",
        "Return Period",
        "Source",
    ],
    "Cash Flows": [
        "Account Code",
        "Date",
        "Type",
        "Amount",
        "Currency",
        "FX Rate to INR",
        "Notes",
    ],
    "Products & Fees": [
        "Account Code",
        "Product",
        "Start Date",
        "End Date",
        "Committed Amount (₹)",
        "Subscribed Amount (₹)",
        "Operation Fee %",
        "Management Fee %",
        "Performance Fee %",
        "Hurdle %",
        "High-Water Mark (Y/N)",
        "CREST Fee %",
        "Effective From",
        "Notes",
    ],
    "Allocation Plan": [
        "Plan Name",
        "Plan Date",
        "Product / Asset Class",
        "Holder Code",
        "Account Code",
        "Target Amount (₹ Cr)",
        "Target %",
        "Expected Return %",
        "Type",
        "Deployment Timeline",
        "Deploy By",
        "Status",
        "Notes",
    ],
    "Review Notes": [
        "ID",
        "Theme",
        "Scope",
        "What the Data Shows",
        "Suggested Direction",
        "Priority",
        "Meeting Date",
        "Next Review Date",
        "Status",
    ],
    "Action Plan": [
        "ID",
        "Action",
        "Detail",
        "Owner",
        "Timing",
        "Due Date",
        "Linked Review ID",
        "Priority",
        "Status",
    ],
    "Data Requests": ["ID", "Item", "Requested On", "Due Date", "Status", "Resolved On"],
    "Notes & Reconciliation": [
        "ID",
        "Topic",
        "Account Code",
        "Related Sheet",
        "Discrepancy Type",
        "Note",
        "Resolution",
        "Resolved On",
    ],
}

# Required columns ("R") of PLAN.md §9.3.
EXPECTED_REQUIRED: dict[str, set[str]] = {
    "Client": {"Client ID", "Client Name", "Client Type", "Status"},
    "Holders": {"Holder Code", "Holder Name", "Holder Type"},
    "Accounts": {
        "Account Code",
        "Holder Code",
        "Account Type",
        "Provider",
        "Currency",
        "Advised (Y/N)",
        "Status",
    },
    "Equity": {
        "Account Code",
        "As-of Date",
        "Instrument Name",
        "Listed (Y/N)",
        "Quantity",
        "Invested (₹)",
        "Current Value (₹)",
    },
    "Mutual Funds": {
        "Account Code",
        "As-of Date",
        "Scheme Name",
        "Units",
        "Invested (₹)",
        "Current Value (₹)",
    },
    "ETFs": {
        "Account Code",
        "As-of Date",
        "Instrument Name",
        "ETF Type",
        "Quantity",
        "Invested (₹)",
        "Current Value (₹)",
    },
    "REITs & InvITs": {
        "Account Code",
        "As-of Date",
        "Instrument Name",
        "Type",
        "Quantity",
        "Invested (₹)",
        "Current Value (₹)",
    },
    "Global & Offshore": {
        "Account Code",
        "As-of Date",
        "Instrument Name",
        "Type",
        "Quantity / Shares",
        "Invested (native)",
        "Current Value (native)",
        "Currency",
        "FX Rate to INR",
    },
    "Cash & Others": {"Account Code", "As-of Date", "Description", "Type", "Current Value (₹)"},
    "PMS Summary": {"Account Code", "As-of Date", "Product", "Total Portfolio Value (₹)"},
    "Cash Flows": {"Account Code", "Date", "Type", "Amount", "Currency"},
    "Products & Fees": {"Account Code", "Product", "Start Date", "Effective From"},
    "Allocation Plan": {"Plan Name", "Plan Date", "Product / Asset Class"},
    "Review Notes": {"Theme"},
    "Action Plan": {"Action", "Status"},
    "Data Requests": {"Item", "Status"},
    "Notes & Reconciliation": {"Topic", "Note"},
}

SHEET_ORDER = [
    "Instructions",
    "Client",
    "Holders",
    "Accounts",
    "Equity",
    "Mutual Funds",
    "ETFs",
    "REITs & InvITs",
    "Global & Offshore",
    "Cash & Others",
    "PMS Summary",
    "Cash Flows",
    "Products & Fees",
    "Allocation Plan",
    "Review Notes",
    "Action Plan",
    "Data Requests",
    "Notes & Reconciliation",
    "Summary",
    "_meta",
    "_lists",
]


@pytest.fixture(scope="module")
def loaded() -> LoadedSpec:
    return load_spec(SPEC_DIR, "IB-T1.0")


@pytest.fixture(scope="module")
def blank(loaded: LoadedSpec) -> bytes:
    return write_template(loaded, TemplateRequest(exported_by="tester", now=NOW))


@pytest.fixture(scope="module")
def workbook(blank: bytes) -> Workbook:
    return load_workbook(BytesIO(blank))


def raw_spec() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(SPEC_FILE.read_text(encoding="utf-8"))
    return data


# --- the spec ---------------------------------------------------------------------------


def test_spec_sheets_follow_the_plan(loaded: LoadedSpec) -> None:
    spec = loaded.spec
    assert spec.version == "IB-T1.0"
    assert spec.author == "CREST"
    assert [s.name for s in spec.sheets] == SHEET_ORDER
    assert [s.index for s in spec.visible_sheets] == list(range(19))
    assert {s.name for s in spec.sheets if s.hidden} == {"_meta", "_lists"}


@pytest.mark.parametrize("sheet_name", list(EXPECTED_HEADERS))
def test_spec_columns_follow_the_plan(loaded: LoadedSpec, sheet_name: str) -> None:
    sheet = loaded.spec.sheet(sheet_name)
    assert [c.header for c in sheet.columns] == EXPECTED_HEADERS[sheet_name]
    assert {c.header for c in sheet.columns if c.required} == EXPECTED_REQUIRED[sheet_name]


def test_advisory_sheets_have_a_system_id_first(loaded: LoadedSpec) -> None:
    for name in ("Review Notes", "Action Plan", "Data Requests", "Notes & Reconciliation"):
        first = loaded.spec.sheet(name).columns[0]
        assert (first.header, first.system, first.type) == ("ID", True, "id")
        assert loaded.spec.sheet(name).apply == "by_id"


def test_enumerations_follow_the_plan(loaded: LoadedSpec) -> None:
    lists = loaded.spec.lists
    account_types = {v.label: v.value for v in lists["account_types"].values}
    assert account_types == {
        "Demat": "demat",
        "PMS": "pms",
        "MF Platform": "mf_platform",
        "MF Folio": "mf_folio",
        "ETF Demat": "etf_demat",
        "Offshore Fund": "offshore_fund",
        "US Broker": "us_broker",
        "AIF": "aif",
        "Bank": "bank",
        "NPS": "nps",
        "Bonds": "bond",
        "FD": "fd",
        "Other": "other",
    }
    assert lists["views"].labels() == [
        "Buy",
        "Accumulate",
        "Hold",
        "Reduce",
        "Sell",
        "Watch",
        "Avoid",
    ]
    assert lists["sleeves"].labels() == [
        "Core Equity",
        "PMS",
        "Mutual Funds",
        "ETFs & Commodities",
        "REITs & InvITs",
        "Global",
        "Debt & Cash",
        "Alternatives",
        "Unlisted",
    ]
    assert [m.key for m in loaded.spec.meta_fields] == [
        "template_version",
        "client_code",
        "data_version",
        "mode",
        "exported_at",
        "exported_by",
        "spec_checksum",
        "file_nonce",
    ]


def test_key_code_patterns(loaded: LoadedSpec) -> None:
    def pattern(sheet: str, key: str) -> re.Pattern[str]:
        return re.compile(loaded.spec.sheet(sheet).column(key).pattern or "")

    assert pattern("Client", "client_code").fullmatch("CCL-000012")
    assert not pattern("Client", "client_code").fullmatch("CCL-0012")
    assert pattern("Holders", "holder_code").fullmatch("RRHUF")
    assert not pattern("Holders", "holder_code").fullmatch("rishi")
    assert not pattern("Holders", "holder_code").fullmatch("A" * 13)
    assert pattern("Accounts", "account_code").fullmatch("RRHUF-PMS-ARGA")
    assert not pattern("Accounts", "account_code").fullmatch("A" * 21)
    assert pattern("Holders", "pan").fullmatch("ABCPE1234F")
    assert pattern("Holders", "pan").fullmatch("XXXXXX1234")


def test_checksum_ignores_formatting(loaded: LoadedSpec) -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", loaded.checksum)
    reformatted = json.dumps(raw_spec(), indent=1)
    assert parse_spec(reformatted).checksum == loaded.checksum
    changed = raw_spec()
    changed["title"] = "Changed"
    assert parse_spec(json.dumps(changed)).checksum != loaded.checksum


def _broken(change: Any) -> str:
    data = raw_spec()
    change(data)
    with pytest.raises(TemplateSpecError) as info:
        parse_spec(json.dumps(data))
    return str(info.value)


def test_spec_validation_rejects_mistakes() -> None:
    def unknown_list(d: dict[str, Any]) -> None:
        d["sheets"][4]["columns"][0]["list"] = "nope"

    def duplicate_header(d: dict[str, Any]) -> None:
        d["sheets"][2]["columns"][1]["header"] = "Holder Code"

    def code_without_list(d: dict[str, Any]) -> None:
        del d["sheets"][3]["columns"][3]["list"]

    def hidden_with_index(d: dict[str, Any]) -> None:
        d["sheets"][-1]["index"] = 21

    def other_author(d: dict[str, Any]) -> None:
        d["author"] = "Someone"

    def gap_in_numbers(d: dict[str, Any]) -> None:
        d["sheets"][5]["index"] = 9

    def bad_sheet_list(d: dict[str, Any]) -> None:
        d["lists"]["account_codes"]["column"] = "nope"

    assert "unknown list" in _broken(unknown_list)
    assert "unique" in _broken(duplicate_header)
    assert "needs a list or a pattern" in _broken(code_without_list)
    assert "numbered" in _broken(hidden_with_index)
    assert "author" in _broken(other_author)
    assert "numbered" in _broken(gap_in_numbers)
    assert "nope" in _broken(bad_sheet_list)


def _column(d: dict[str, Any], sheet: str, key: str) -> dict[str, Any]:
    found = next(s for s in d["sheets"] if s["name"] == sheet)
    column: dict[str, Any] = next(c for c in found["columns"] if c["key"] == key)
    return column


def _sheet(d: dict[str, Any], name: str) -> dict[str, Any]:
    sheet: dict[str, Any] = next(s for s in d["sheets"] if s["name"] == name)
    return sheet


def test_spec_validation_rejects_more_mistakes() -> None:
    def yn_with_wrong_list(d: dict[str, Any]) -> None:
        _column(d, "Accounts", "is_advised")["list"] = "views"

    def both_minimums(d: dict[str, Any]) -> None:
        _column(d, "Equity", "quantity")["min_exclusive"] = 0

    def length_on_a_date(d: dict[str, Any]) -> None:
        _column(d, "Equity", "as_of_date")["max_length"] = 10

    def missing_meta_field(d: dict[str, Any]) -> None:
        d["meta_fields"] = [m for m in d["meta_fields"] if m["key"] != "spec_checksum"]

    def holdings_without_account(d: dict[str, Any]) -> None:
        _column(d, "Equity", "account_code")["key"] = "account"

    def summary_applied(d: dict[str, Any]) -> None:
        _sheet(d, "Summary")["apply"] = "holdings_snapshot"

    def reserved_name(d: dict[str, Any]) -> None:
        _sheet(d, "Summary")["name"] = "History"

    def unknown_asset_class(d: dict[str, Any]) -> None:
        d["sheet_asset_classes"]["Equity"] = ["equty"]

    def type_outside_the_sheet(d: dict[str, Any]) -> None:
        d["sheet_asset_classes"]["Cash & Others"] = ["cash"]

    def bad_regex(d: dict[str, Any]) -> None:
        _column(d, "Holders", "pan")["pattern"] = "(["

    def case_only_duplicate(d: dict[str, Any]) -> None:
        _sheet(d, "Summary")["name"] = "holders"

    def asset_type_without_list(d: dict[str, Any]) -> None:
        column = _column(d, "REITs & InvITs", "trust_type")
        del column["list"]
        column["pattern"] = "^[a-z]+$"

    def client_without_code(d: dict[str, Any]) -> None:
        _column(d, "Client", "client_code")["key"] = "code"

    def exclusive_percent(d: dict[str, Any]) -> None:
        _column(d, "Products & Fees", "management_fee_pct")["min_exclusive"] = 0

    def duplicate_default(d: dict[str, Any]) -> None:
        d["lists"]["sleeves"]["defaults"].append("PMS")

    assert "Y/N list" in _broken(yn_with_wrong_list)
    assert "not both" in _broken(both_minimums)
    assert "max_length" in _broken(length_on_a_date)
    assert "meta_fields" in _broken(missing_meta_field)
    assert "account_code" in _broken(holdings_without_account)
    assert "cannot be applied" in _broken(summary_applied)
    assert "not a valid Excel sheet name" in _broken(reserved_name)
    assert "equty" in _broken(unknown_asset_class)
    assert "not allowed on this sheet" in _broken(type_outside_the_sheet)
    assert "not a valid regex" in _broken(bad_regex)
    assert "unique" in _broken(duplicate_default)
    assert "ignoring case" in _broken(case_only_duplicate)
    assert "enum list" in _broken(asset_type_without_list)
    assert "client_code" in _broken(client_without_code)
    assert "min_exclusive" in _broken(exclusive_percent)
    with pytest.raises(TemplateSpecError, match="not valid JSON"):
        parse_spec("{")


def test_asset_classes_follow_the_plan(loaded: LoadedSpec) -> None:
    assert [v.value for v in loaded.spec.lists["asset_classes"].values] == [
        "equity", "unlisted_equity", "mutual_fund", "etf", "reit", "invit", "us_equity",
        "offshore_fund", "aif", "bond", "fd", "nps", "cash", "payable", "structured", "other",
    ]  # fmt: skip


def test_load_refuses_a_bad_version(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a template version"):
        load_spec(SPEC_DIR, "../IB-T1.0")
    (tmp_path / "IB-T9.0.json").write_text(SPEC_FILE.read_text(encoding="utf-8"), "utf-8")
    with pytest.raises(ValueError, match=r"declares version IB-T1\.0"):
        load_spec(tmp_path, "IB-T9.0")


def test_docs_are_generated_from_the_spec(loaded: LoadedSpec) -> None:
    expected = render_markdown(loaded)
    actual = DOCS_FILE.read_text(encoding="utf-8")
    hint = "run: python -m app.cli template-docs --out ../../docs/template-spec.md"
    assert actual == expected, hint


# --- the blank workbook -----------------------------------------------------------------


def test_workbook_sheets_order_and_visibility(workbook: Workbook) -> None:
    assert workbook.sheetnames == SHEET_ORDER
    states = {ws.title: ws.sheet_state for ws in workbook.worksheets}
    assert states.pop("_meta") == "hidden"
    assert states.pop("_lists") == "hidden"
    assert set(states.values()) == {"visible"}
    assert workbook.active is not None and workbook.active.title == "Instructions"
    assert workbook.security is not None and workbook.security.lockStructure


def test_workbook_properties_name_only_crest(blank: bytes, workbook: Workbook) -> None:
    assert workbook.properties.creator == "CREST"
    assert workbook.properties.lastModifiedBy == "CREST"
    with zipfile.ZipFile(BytesIO(blank)) as archive:
        app = archive.read("docProps/app.xml").decode()
        core = archive.read("docProps/core.xml").decode()
        names = archive.namelist()
    assert "<Application>IntelBook</Application>" in app
    assert "openpyxl" not in (app + core).lower()
    assert not [n for n in names if "vba" in n.lower() or n.endswith(".bin")]


def test_no_cell_formulas(blank: bytes) -> None:
    with zipfile.ZipFile(BytesIO(blank)) as archive:
        for name in archive.namelist():
            if name.startswith("xl/worksheets/sheet"):
                assert not re.search(r"<f[ >/]", archive.read(name).decode()), name


@pytest.mark.parametrize("sheet_name", [n for n in EXPECTED_HEADERS if n != "Client"])
def test_table_sheet_layout(loaded: LoadedSpec, workbook: Workbook, sheet_name: str) -> None:
    ws = workbook[sheet_name]
    sheet = loaded.spec.sheet(sheet_name)
    assert [c.value for c in ws[1]] == EXPECTED_HEADERS[sheet_name]
    assert ws.freeze_panes == "A2"
    protection = ws.protection
    assert protection.sheet and not protection.password
    # openpyxl: True blocks the action. Rows can be added, deleted, sorted and filtered;
    # columns cannot be added or removed and cells keep their format.
    assert not any(
        (protection.insertRows, protection.deleteRows, protection.sort, protection.autoFilter)
    )
    assert all((protection.insertColumns, protection.deleteColumns, protection.formatCells))
    for index, column in enumerate(sheet.columns, start=1):
        dim = ws.column_dimensions[get_column_letter(index)]
        assert not dim.protection.locked  # rows can be deleted
        if column.system:
            assert dim.fill.fgColor.rgb.endswith(SYSTEM_FILL.fgColor.rgb[-6:])
            guard = _validation_for(ws, get_column_letter(index))[0]
            assert (guard.type, guard.formula1, guard.errorStyle) == ("textLength", "0", "stop")
        cell = ws.cell(row=1, column=index)
        colour = cell.fill.fgColor.rgb
        if column.system:
            assert colour.endswith(SYSTEM_FILL.fgColor.rgb[-6:])
        elif column.required:
            assert colour.endswith(REQUIRED_FILL.fgColor.rgb[-6:])
        else:
            assert colour.endswith("FFFFFF")
        assert cell.protection.locked
        assert cell.comment is not None and cell.comment.author == "CREST"
    assert ws.max_row == 1  # blank: headers only


def test_columns_right_of_the_spec_are_unlocked(blank: bytes) -> None:
    # Protected Excel refuses to delete a row holding a locked cell.
    with zipfile.ZipFile(BytesIO(blank)) as archive:
        workbook_xml = archive.read("xl/workbook.xml").decode()
        rels = archive.read("xl/_rels/workbook.xml.rels").decode()
        sheet_id = re.search(
            r'<sheet name="Accounts" sheetId="\d+" [^>]*r:id="(rId\d+)"', workbook_xml
        )
        assert sheet_id
        target = re.search(
            rf'Id="{sheet_id.group(1)}"[^>]*Target="([^"]+)"|Target="([^"]+)"[^>]*Id="{sheet_id.group(1)}"',
            rels,
        )
        assert target
        path = "xl/" + (target.group(1) or target.group(2)).removeprefix("/xl/")
        sheet_xml = archive.read(path).decode()
    extra = re.search(r'<col [^>]*min="16" max="16384"', sheet_xml)
    assert extra, "no unlocked style on columns P:XFD of Accounts"
    wb = load_workbook(BytesIO(blank))
    extra_dim = wb["Accounts"].column_dimensions["P"]
    assert (extra_dim.min, extra_dim.max) == (16, 16384)
    assert not extra_dim.protection.locked


def _validation_for(ws: Worksheet, column_letter: str) -> list[Any]:
    return [
        dv
        for dv in ws.data_validations.dataValidation
        if str(dv.sqref).startswith(f"{column_letter}2:")
    ]


def test_dropdowns(workbook: Workbook) -> None:
    accounts = workbook["Accounts"]
    account_type = _validation_for(accounts, "D")[0]
    assert account_type.type == "list"
    assert account_type.errorStyle == "stop"
    assert account_type.formula1.startswith("'_lists'!$")
    holder_code = _validation_for(accounts, "B")[0]
    assert holder_code.errorStyle == "warning"
    assert "'Holders'!$A$2" in holder_code.formula1
    equity = workbook["Equity"]
    account_code = _validation_for(equity, "A")[0]
    assert "'Accounts'!$A$2" in account_code.formula1
    assert str(account_code.sqref) == "A2:A20001"
    as_of = _validation_for(equity, "B")[0]
    assert as_of.type == "date"
    # Products come from IntelBook: none in a blank file without a database, so no dropdown.
    assert _validation_for(accounts, "J") == []
    # Sleeves have defaults.
    assert _validation_for(accounts, "K")[0].type == "list"
    # Allocation targets: products, then the fixed asset classes.
    target = _validation_for(workbook["Allocation Plan"], "C")[0]
    assert target.type == "list" and target.errorStyle == "warning"


def test_percent_columns(workbook: Workbook) -> None:
    ws = workbook["Products & Fees"]
    # Not a percent format: Excel would multiply a typed 0.5 by 100.
    assert ws.column_dimensions["H"].number_format == "General"
    check = _validation_for(ws, "H")[0]
    assert (check.type, check.formula1, check.formula2) == ("decimal", "-1000", "1000")


def test_validation_titles_fit_excel_limits(workbook: Workbook) -> None:
    for ws in workbook.worksheets:
        for dv in ws.data_validations.dataValidation:
            assert len(dv.errorTitle or "") <= 32
            assert len(dv.error or "") <= 255


def test_lists_sheet_holds_the_labels(loaded: LoadedSpec, workbook: Workbook) -> None:
    ws = workbook["_lists"]
    columns = {ws.cell(row=1, column=c).value: c for c in range(1, ws.max_column + 1)}
    col = columns["account_types"]
    labels = [ws.cell(row=r, column=col).value for r in range(2, 15)]
    assert labels == loaded.spec.lists["account_types"].labels()
    assert "account_codes" not in columns  # taken from the Accounts sheet itself
    targets = columns["plan_targets"]
    target_labels = [ws.cell(row=r, column=targets).value for r in range(2, 18)]
    assert target_labels == loaded.spec.lists["asset_classes"].labels()  # no products yet


def test_meta_sheet(loaded: LoadedSpec, workbook: Workbook) -> None:
    ws = workbook["_meta"]
    meta = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value for r in range(2, 10)}
    assert meta["template_version"] == "IB-T1.0"
    assert meta["mode"] == "blank"
    assert meta["client_code"] in ("", None)
    assert meta["data_version"] == "0"
    assert meta["exported_at"] == "2026-03-31T12:00:00Z"
    assert meta["exported_by"] == "tester"
    assert meta["spec_checksum"] == loaded.checksum
    assert re.fullmatch(r"[0-9a-f]{32}", str(meta["file_nonce"]))


def test_each_file_has_its_own_nonce(loaded: LoadedSpec) -> None:
    def nonce(content: bytes) -> object:
        return load_workbook(BytesIO(content))["_meta"]["B9"].value

    request = TemplateRequest(now=NOW)
    assert nonce(write_template(loaded, request)) != nonce(write_template(loaded, request))


def test_client_sheet_and_client_code(loaded: LoadedSpec) -> None:
    content = write_template(loaded, TemplateRequest(client_code="CCL-000012", now=NOW))
    wb = load_workbook(BytesIO(content))
    ws = wb["Client"]
    assert [ws.cell(row=r, column=1).value for r in range(2, 11)] == EXPECTED_HEADERS["Client"]
    assert ws["B2"].value == "CCL-000012"
    assert not ws["B3"].protection.locked
    assert ws["A3"].protection.locked
    assert wb["_meta"]["B3"].value == "CCL-000012"


def test_database_lists_can_be_filled(loaded: LoadedSpec) -> None:
    content = write_template(
        loaded, TemplateRequest(lists={"products": ["Arga PMS", "CREST Global"]}, now=NOW)
    )
    wb = load_workbook(BytesIO(content))
    assert _validation_for(wb["Accounts"], "J")[0].type == "list"
    lists = wb["_lists"]
    names = [c.value for c in lists[1]]
    targets = names.index("plan_targets") + 1
    assert lists.cell(row=2, column=targets).value == "Arga PMS"
    assert lists.cell(row=4, column=targets).value == "Equity"
    with pytest.raises(ValueError, match="not database lists"):
        write_template(loaded, TemplateRequest(lists={"account_types": ["x"]}))


def test_requests_that_are_refused(loaded: LoadedSpec) -> None:
    with pytest.raises(ValueError, match="CCL-000001"):
        write_template(loaded, TemplateRequest(client_code="12"))
    with pytest.raises(ValueError, match="for a client"):
        write_template(loaded, TemplateRequest(mode="current"))


def test_reads_back_with_the_upload_settings(blank: bytes) -> None:
    # The upload reader opens files read-only with cached values (PLAN.md §10.2 step 7).
    wb = load_workbook(BytesIO(blank), read_only=True, data_only=True)
    meta = wb["_meta"]
    rows = {str(r[0]): r[1] for r in meta.iter_rows(min_row=2, values_only=True)}
    assert rows["template_version"] == "IB-T1.0"
    for name in ("Equity", "Review Notes"):
        header = next(wb[name].iter_rows(min_row=1, max_row=1, values_only=True))
        assert list(header) == EXPECTED_HEADERS[name]
    client = [r[0] for r in wb["Client"].iter_rows(min_row=2, values_only=True)]
    assert client == EXPECTED_HEADERS["Client"]
    wb.close()


def test_text_is_never_a_formula(tmp_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    set_text(ws["A1"], '=HYPERLINK("http://example.test")')
    path = tmp_path / "t.xlsx"
    wb.save(path)
    again = load_workbook(path)["Sheet"]["A1"]
    assert again.data_type == "s"
    assert again.value == '=HYPERLINK("http://example.test")'
    assert again.quotePrefix  # stays text when edited in Excel (PLAN.md §22.8)
    set_text(ws["A2"], "Plain")
    assert not ws["A2"].quotePrefix


def test_filename() -> None:
    assert template_filename("CCL-000012", "blank", date(2026, 3, 31)) == (
        "IntelBook_CCL-000012_2026-03-31_blank.xlsx"
    )
    assert template_filename(None, "blank", date(2026, 3, 31)) == "IntelBook_2026-03-31_blank.xlsx"


def test_cli_writes_a_blank_template(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["template-blank", "--out", str(tmp_path), "--client-code", "CCL-000001"]) == 0
    files = list(tmp_path.glob("IntelBook_CCL-000001_*_blank.xlsx"))
    assert len(files) == 1
    assert load_workbook(files[0])["Client"]["B2"].value == "CCL-000001"
    assert "Blank IB-T1.0 template written" in capsys.readouterr().out


def test_cli_creates_the_output_folder(tmp_path: Path) -> None:
    out = tmp_path / "new" / "templates"
    assert cli.main(["template-blank", "--out", str(out)]) == 0
    assert len(list(out.glob("IntelBook_*_blank.xlsx"))) == 1
    named = tmp_path / "other" / "file.xlsx"
    assert cli.main(["template-blank", "--out", str(named)]) == 0
    assert named.is_file()


def test_cli_reports_bad_input(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert cli.main(["template-blank", "--out", str(tmp_path), "--client-code", "12"]) == 2
    assert "CCL-000001" in capsys.readouterr().err
    assert cli.main(["template-blank", "--out", str(tmp_path), "--version", "foo"]) == 2
    assert "not a template version" in capsys.readouterr().err
