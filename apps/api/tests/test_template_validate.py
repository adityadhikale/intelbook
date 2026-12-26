"""Routing and field-level business rules (PLAN.md §10.2 steps 8 and 11, §11.2).

Real template files filled in with openpyxl, read by the reader, then validated. No database:
the codes that exist are passed in. Synthetic data only.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from app.core.config import get_settings
from app.template.reader import Issue, ReadResult, read_workbook
from app.template.spec import LoadedSpec, load_spec
from app.template.validate import (
    FeeStarts,
    KnownCodes,
    Limits,
    StoredAccount,
    investment_changes,
    isin_check_digit_ok,
    product_key,
    referenced_codes,
    validate,
)
from app.template.writer import TemplateRequest, write_template

SPEC_DIR: Path = get_settings().template_spec_dir
TODAY = date(2026, 12, 18)
APPLE = "US0378331005"  # a real ISIN with a valid check digit
RELIANCE = "INE002A01018"


def loader(version: str) -> LoadedSpec:
    return load_spec(SPEC_DIR, version)


@pytest.fixture(scope="module")
def blank() -> bytes:
    return write_template(loader("IB-T1.0"), TemplateRequest(client_code="CCL-000001"))


def put(wb: Workbook, sheet: str, row: int, **values: Any) -> None:
    spec = loader("IB-T1.0").spec
    columns = next(s for s in spec.sheets if s.name == sheet).columns
    ws = wb[sheet]
    for index, column in enumerate(columns, start=1):
        if column.key in values:
            ws.cell(row=row, column=index, value=values[column.key])


def holder(wb: Workbook, row: int, code: str = "H1", **extra: Any) -> None:
    put(wb, "Holders", row, holder_code=code, name="Test Holder", holder_type="individual", **extra)


def account(
    wb: Workbook, row: int, code: str = "A1", holder_code: str = "H1", **extra: Any
) -> None:
    values: dict[str, Any] = {
        "account_code": code, "holder_code": holder_code, "account_type": "demat",
        "provider": "Test Broker", "currency": "INR", "is_advised": "Y", "status": "active",
    }  # fmt: skip
    put(wb, "Accounts", row, **{**values, **extra})


def equity(wb: Workbook, row: int, name: str = "Alpha Ltd", **extra: Any) -> None:
    values: dict[str, Any] = {
        "account_code": "A1", "as_of_date": date(2026, 12, 1), "instrument_name": name,
        "is_listed": "Y", "quantity": 10, "invested": 1000, "market_value": 1200,
    }  # fmt: skip
    put(wb, "Equity", row, **{**values, **extra})


def run(
    blank: bytes,
    change: Any,
    known: KnownCodes | None = None,
    limits: Limits | None = None,
) -> list[Issue]:
    wb = load_workbook(BytesIO(blank))
    client = wb["Client"]  # the required Client fields, so the rest of the file can be judged
    client["B3"], client["B4"], client["B9"] = "Test Client", "family", "active"
    change(wb)
    out = BytesIO()
    wb.save(out)
    result = read_workbook(out.getvalue(), loader)
    assert not result.errors, [i.message for i in result.errors]  # the fixture rows are readable
    return validate(result, known or KnownCodes(), TODAY, limits)


def codes(issues: list[Issue]) -> list[str]:
    return [i.code for i in issues]


def base(wb: Workbook) -> None:
    holder(wb, 2)
    account(wb, 2)


# --- ISIN ------------------------------------------------------------------------------------


def test_isin_check_digit() -> None:
    assert isin_check_digit_ok(APPLE)
    assert isin_check_digit_ok(RELIANCE)
    assert not isin_check_digit_ok("US0378331006")  # one digit off
    assert not isin_check_digit_ok("INE002A0101")  # too short
    assert not isin_check_digit_ok("")


# --- clean file ------------------------------------------------------------------------------


def test_a_clean_file_has_no_issues(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, isin=RELIANCE)

    assert run(blank, change) == []


def test_nothing_is_checked_when_the_file_is_not_the_template() -> None:
    result = ReadResult()  # no spec: it could not be read
    assert validate(result, KnownCodes(), TODAY) == []


# --- routing ---------------------------------------------------------------------------------


def test_a_code_is_looked_up_in_the_file_first_then_the_database(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, "H1")
        account(wb, 2, "A1", "H1")  # both in the file
        account(wb, 3, "A2", "H-DB")  # holder only in the database
        equity(wb, 2, account_code="A1")
        equity(wb, 3, "Beta Ltd", account_code="A-DB")  # account only in the database

    known = KnownCodes(accounts=frozenset({"A-DB"}), holders=frozenset({"H-DB"}))
    assert run(blank, change, known) == []


def test_an_unknown_account_and_an_unknown_holder(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1", "NOPE")
        equity(wb, 2, account_code="A9")

    issues = run(blank, change)
    assert codes(issues) == ["E-207", "E-206"]
    assert issues[0].message == (
        "Accounts row 2: Holder Code 'NOPE' not found. Add it to the Holders sheet first."
    )
    assert issues[1].message == (
        "Equity row 2: Account Code 'A9' not found. Add it to the Accounts sheet first."
    )
    assert (issues[1].sheet, issues[1].row) == ("Equity", 2)


def test_a_code_that_belongs_to_another_client_is_e208_not_not_found(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1", "H-OTHER")
        equity(wb, 2, account_code="A-OTHER")

    known = KnownCodes(
        accounts_elsewhere=frozenset({"A-OTHER"}), holders_elsewhere=frozenset({"H-OTHER"})
    )
    issues = run(blank, change, known)
    assert codes(issues) == ["E-208", "E-208"]
    assert issues[1].message == "Equity row 2: 'A-OTHER' belongs to another client."


def test_codes_are_compared_without_case_or_spaces(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, "H1")
        account(wb, 2, "A1", "h1 ")
        equity(wb, 2, account_code=" a1")

    assert run(blank, change) == []


def test_an_optional_account_reference_is_still_checked(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Notes & Reconciliation", 2, topic="t", note="n", account_code="GHOST")

    assert codes(run(blank, change)) == ["E-206"]


def test_referenced_codes_lists_what_the_file_mentions(blank: bytes) -> None:
    wb = load_workbook(BytesIO(blank))
    holder(wb, 2, "H1")
    account(wb, 2, "A1", "H1")
    equity(wb, 2, account_code="a2")
    out = BytesIO()
    wb.save(out)
    accounts, holders = referenced_codes(read_workbook(out.getvalue(), loader))
    assert accounts == {"A1", "A2"} and holders == {"H1"}


# --- duplicate keys --------------------------------------------------------------------------


def test_a_holder_or_account_code_twice_is_e212(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, "H1")
        holder(wb, 3, "h1")
        account(wb, 2, "A1")
        account(wb, 3, "A1")
        account(wb, 4, "A1")

    issues = run(blank, change)
    assert codes(issues) == ["E-212", "E-212"]
    assert issues[0].message == "Holders: 'H1' appears twice (rows 2, 3)."
    assert issues[1].message == "Accounts: 'A1' appears twice (rows 2, 3, 4)."


# --- dates -----------------------------------------------------------------------------------


def test_future_dates_are_errors_and_old_ones_warnings(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, as_of_date=date(2026, 12, 19))  # tomorrow
        equity(wb, 3, "Beta Ltd", as_of_date=TODAY)  # today is fine
        equity(wb, 4, "Gamma Ltd", as_of_date=date(2025, 12, 1))  # 382 days
        equity(wb, 5, "Delta Ltd", as_of_date=date(2025, 12, 14))  # 369 days
        put(wb, "Cash Flows", 2, account_code="A1", date=date(2027, 1, 1), flow_type="deposit",
            amount=5, currency="INR")  # fmt: skip

    issues = run(blank, change)
    assert [(i.code, i.sheet, i.row) for i in issues] == [
        ("E-210", "Equity", 2),
        ("W-211", "Equity", 4),
        ("E-210", "Cash Flows", 2),
    ]
    assert issues[0].message == "Equity row 2: date 19-Dec-2026 is in the future."
    assert issues[1].level == "warning"
    assert issues[1].message == ("Equity row 4: As-of Date 01-Dec-2025 is more than a year old.")


def test_the_age_limit_is_a_setting(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, as_of_date=date(2026, 11, 1))

    assert run(blank, change) == []
    assert codes(run(blank, change, limits=Limits(max_snapshot_age_days=30))) == ["W-211"]


# --- holders and accounts --------------------------------------------------------------------


def test_a_bad_pan_is_e214_and_the_message_does_not_repeat_it(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, "H1", pan="ABCPE1234F")  # valid
        holder(wb, 3, "H2", pan="XXXXXX1234")  # the masked form a pre-filled file carries
        holder(wb, 4, "H3", pan="ABCDE12345")  # not a PAN

    issues = run(blank, change)
    assert codes(issues) == ["E-214"]
    assert issues[0].message == "Holders row 4: PAN 'XXXXXX2345' is not valid."
    assert "ABCDE" not in issues[0].message


def test_a_closed_account_needs_a_closing_date(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1", status="closed")
        account(wb, 3, "A2", status="closed", closed_on=date(2026, 6, 30))
        account(wb, 4, "A3", status="active")

    issues = run(blank, change)
    assert codes(issues) == ["E-215"]
    assert issues[0].row == 2


# --- instruments -----------------------------------------------------------------------------


def test_an_isin_with_a_wrong_check_digit_is_e220(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, isin="INE002A01019")
        equity(wb, 3, "Beta Ltd", isin=RELIANCE)
        put(wb, "Global & Offshore", 2, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Apple", isin_or_ticker="US0378331006", global_type="us_equity",
            quantity=1, invested=1, market_value=1, currency="USD", fx_rate=84)  # fmt: skip
        put(wb, "Global & Offshore", 3, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Apple 2", isin_or_ticker="AAPL", global_type="us_equity",
            quantity=1, invested=1, market_value=1, currency="USD", fx_rate=84)  # fmt: skip

    issues = run(blank, change)
    assert [(i.code, i.sheet, i.row) for i in issues] == [
        ("E-220", "Equity", 2),
        ("E-220", "Global & Offshore", 2),
    ]  # a ticker is left for the matcher
    assert issues[0].message == (
        "Equity row 2: ISIN 'INE002A01019' is not valid. Leave blank if unknown."
    )


def test_the_same_instrument_twice_for_an_account_and_date_is_e240(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Reliance Industries", isin=RELIANCE)
        equity(wb, 3, "Reliance Inds Ltd", isin=RELIANCE)  # same ISIN, another spelling
        equity(wb, 4, "Alpha Ltd")
        equity(wb, 5, "ALPHA  ltd.")  # same name once normalised
        equity(wb, 6, "Alpha Ltd", as_of_date=date(2026, 11, 1))  # another date: fine

    issues = run(blank, change)
    assert codes(issues) == ["E-240", "E-240"]
    assert issues[0].message == (
        "Equity rows 2, 3: Reliance Inds Ltd appears twice for A1 on 01-Dec-2026. Combine them."
    )
    assert issues[1].row == 5


def test_one_fund_in_two_folios_and_two_cash_lines_that_differ_are_not_duplicates(
    blank: bytes,
) -> None:
    def fund(wb: Workbook, row: int, folio: str | None) -> None:
        put(wb, "Mutual Funds", row, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Beta Fund", amfi_code="119551", folio=folio, quantity=1,
            invested=1, market_value=1)  # fmt: skip

    def cash(wb: Workbook, row: int, name: str, maturity: date | None) -> None:
        put(wb, "Cash & Others", row, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name=name, cash_type="fd", maturity_date=maturity,
            market_value=5)  # fmt: skip

    def change(wb: Workbook) -> None:
        base(wb)
        fund(wb, 2, "F-1")
        fund(wb, 3, "F-2")  # another folio: fine
        fund(wb, 4, "f-1")  # the first folio again: a duplicate
        fund(wb, 5, None)
        fund(wb, 6, None)  # no folio twice: a duplicate
        cash(wb, 2, "FD HDFC", date(2027, 3, 1))
        cash(wb, 3, "FD HDFC", date(2027, 6, 1))  # another maturity: fine
        cash(wb, 4, "FD ICICI", date(2027, 3, 1))  # another description: fine
        cash(wb, 5, "fd  hdfc", date(2027, 3, 1))  # the first one again: a duplicate

    issues = run(blank, change)
    assert [(i.code, i.sheet, i.row) for i in issues] == [
        ("E-240", "Mutual Funds", 4),
        ("E-240", "Mutual Funds", 6),
        ("E-240", "Cash & Others", 5),
    ]


def test_an_isin_repeated_on_two_sheets_is_one_instrument_but_a_name_is_not(
    blank: bytes,
) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Fund", isin=RELIANCE)
        put(wb, "ETFs", 2, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Other name", isin=RELIANCE, etf_type="equity", quantity=1,
            invested=1, market_value=1)  # fmt: skip
        equity(wb, 3, "Shared Name")
        put(wb, "Cash & Others", 2, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Shared Name", cash_type="cash", market_value=5)  # fmt: skip

    issues = run(blank, change)
    assert codes(issues) == ["E-240"]
    assert issues[0].message.startswith("Equity row 2 and ETFs row 2: Other name appears twice")


# --- currency --------------------------------------------------------------------------------


def test_a_foreign_currency_cash_flow_needs_an_fx_rate(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Cash Flows", 2, account_code="A1", date=date(2026, 12, 1), flow_type="deposit",
            amount=5, currency="USD")  # fmt: skip
        put(wb, "Cash Flows", 3, account_code="A1", date=date(2026, 12, 2), flow_type="deposit",
            amount=5, currency="USD", fx_rate=84)  # fmt: skip
        put(wb, "Cash Flows", 4, account_code="A1", date=date(2026, 12, 3), flow_type="deposit",
            amount=5, currency="INR")  # fmt: skip

    issues = run(blank, change)
    assert [(i.code, i.sheet, i.row) for i in issues] == [
        ("E-260", "Cash Flows", 2),
    ]
    assert issues[0].message == "Cash Flows row 2: FX Rate to INR is required for USD."


# --- allocation plan -------------------------------------------------------------------------


def test_plan_lines_need_a_target_and_percentages_should_total_100(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for row, pct in ((2, 60), (3, 30)):  # 90%
            put(wb, "Allocation Plan", row, plan_name="Plan A", plan_date=date(2026, 12, 1),
                target="equity", target_pct=pct)  # fmt: skip
        for row, pct in ((4, 60), (5, 40.2)):  # 100.2%: inside the half-point tolerance
            put(wb, "Allocation Plan", row, plan_name="Plan B", plan_date=date(2026, 12, 1),
                target="equity", target_pct=pct)  # fmt: skip
        put(wb, "Allocation Plan", 6, plan_name="Plan C", plan_date=date(2026, 12, 1),
            target="equity")  # no amount and no percent  # fmt: skip

    issues = run(blank, change)
    assert [(i.code, i.level, i.row) for i in issues] == [
        ("E-230", "error", 6),
        ("W-231", "warning", 2),
    ]
    assert issues[0].message == "Allocation Plan row 6: give a Target Amount or a Target %."
    assert issues[1].message == "Plan 'Plan A' targets add up to 90%."


def test_a_plan_with_amount_only_lines_is_not_totalled(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Allocation Plan", 2, plan_name="P", plan_date=date(2026, 12, 1),
            target="equity", target_pct=40)  # fmt: skip
        put(wb, "Allocation Plan", 3, plan_name="P", plan_date=date(2026, 12, 1),
            target="debt", target_amount_cr=Decimal(2))  # fmt: skip

    assert run(blank, change) == []


# --- review fixes ----------------------------------------------------------------------------


def run_allowing_reader_errors(blank: bytes, change: Any) -> tuple[ReadResult, list[Issue]]:
    wb = load_workbook(BytesIO(blank))
    client = wb["Client"]
    client["B3"], client["B4"], client["B9"] = "Test Client", "family", "active"
    change(wb)
    out = BytesIO()
    wb.save(out)
    result = read_workbook(out.getvalue(), loader)
    return result, validate(result, KnownCodes(), TODAY)


def test_a_cell_the_reader_rejected_is_not_also_reported_missing(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1", status="closed", closed_on="31/13/2026")  # not a date
        put(wb, "Cash Flows", 2, account_code="A1", date=date(2026, 12, 1), flow_type="deposit",
            amount=5, currency="USD", fx_rate="abc")  # fmt: skip
        put(wb, "Allocation Plan", 2, plan_name="P", plan_date=date(2026, 12, 1),
            target="equity", target_pct="sixty")  # fmt: skip

    result, issues = run_allowing_reader_errors(blank, change)
    assert sorted(i.code for i in result.errors) == ["E-202", "E-202", "E-203"]  # said once each
    assert issues == []  # and nothing more from the business rules


def test_pan_type_that_does_not_match_the_holder_type_is_w121(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, "H1", pan="ABCHE1234F")  # H is for a HUF; the holder is an individual
        holder(wb, 3, "H2", pan="ABCPE1234F")
        holder(wb, 4, "H3", pan="XXXXXX1234")  # masked: nothing to compare

    issues = run(blank, change)
    assert [(i.code, i.level, i.row) for i in issues] == [("W-121", "warning", 2)]
    assert issues[0].message == ("Holders row 2: PAN type does not match Holder Type Individual.")


def test_one_amfi_code_written_two_ways_is_one_instrument(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for row, code in ((2, "119551.0"), (3, 119551)):
            put(wb, "Mutual Funds", row, account_code="A1", as_of_date=date(2026, 12, 1),
                instrument_name=f"Fund {row}", amfi_code=code, quantity=1, invested=1,
                market_value=1)  # fmt: skip

    assert codes(run(blank, change)) == ["E-240"]


def test_plan_names_are_grouped_ignoring_case(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for row, name in ((2, "Plan A"), (3, "plan a")):
            put(wb, "Allocation Plan", row, plan_name=name, plan_date=date(2026, 12, 1),
                target="equity", target_pct=50)  # fmt: skip

    assert run(blank, change) == []  # 100% together, not two plans at 50%


def test_the_age_limit_is_inclusive_and_pms_dates_are_checked(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, as_of_date=date(2025, 12, 13))  # exactly 370 days: allowed
        equity(wb, 3, "Beta Ltd", as_of_date=date(2025, 12, 12))  # 371 days
        put(wb, "PMS Summary", 2, account_code="A1", as_of_date=date(2026, 12, 19),
            product="Pinetree", total_value=5)  # fmt: skip

    issues = run(blank, change)
    assert [(i.code, i.sheet, i.row) for i in issues] == [
        ("W-211", "Equity", 3),
        ("E-210", "PMS Summary", 2),
    ]


def test_a_code_held_by_this_client_and_another_is_this_clients(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2, "H1")
        account(wb, 2, "A1", "H1")
        equity(wb, 2, account_code="SAME")

    known = KnownCodes(accounts=frozenset({"SAME"}), accounts_elsewhere=frozenset({"SAME"}))
    assert run(blank, change, known) == []


# --- what the commit would refuse to save (E-216 to E-219, E-241) -----------------------------


STORED = {
    "OPEN": StoredAccount("pms", True, "active", date(2020, 1, 1)),
    "SHUT": StoredAccount("demat", False, "closed", date(2020, 1, 1), date(2026, 6, 30)),
}


def _saved(blank: bytes, code: str = "A1", **values: Any) -> list[tuple[str, str]]:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, code, **values)

    known = KnownCodes(accounts=frozenset(STORED), stored=STORED)
    return [(i.code, i.message.removeprefix("Accounts row 2: ")) for i in run(blank, change, known)]


ACTIVE_WITH_DATE = (
    "an Active account cannot have a Closed On date. Set Status to Closed, or clear the date."
)


@pytest.mark.parametrize(
    ("code", "values", "expected"),
    [
        ("A1", {"account_type": "pms"}, [("E-216", "Product is required for a PMS account.")]),
        ("A1", {"account_type": "pms", "product": "Dummy Fund"}, []),
        ("OPEN", {"account_type": "pms"}, []),  # IntelBook has its product
        ("SHUT", {"account_type": "pms", "status": "closed", "closed_on": date(2026, 6, 30)},
         [("E-216", "Product is required for a PMS account.")]),
        ("A1", {"closed_on": date(2026, 6, 30)}, [("E-217", ACTIVE_WITH_DATE)]),
        ("SHUT", {}, [("E-217", "this account is closed in IntelBook. Reopen it in the portal "
                       "first.")]),
        ("A1", {"status": "closed", "closed_on": date(2026, 12, 19)},
         [("E-218", "Closed On 19-Dec-2026 is in the future.")]),
        ("A1", {"status": "closed", "closed_on": TODAY}, []),
        ("A1", {"opened_on": date(2026, 12, 19)},
         [("E-218", "Opened On 19-Dec-2026 is in the future.")]),
        ("A1", {"status": "closed", "opened_on": date(2026, 5, 2), "closed_on": date(2026, 5, 1)},
         [("E-218", "Closed On is before Opened On.")]),
        ("OPEN", {"account_type": "pms", "status": "closed", "closed_on": date(2019, 1, 1)},
         [("E-218", "Closed On is before Opened On.")]),  # opened in IntelBook in 2020
    ],
)  # fmt: skip
def test_an_account_the_commit_would_refuse(
    blank: bytes, code: str, values: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    assert _saved(blank, code, **values) == expected


def test_a_product_must_be_in_the_list(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, product="  dummy FUND ")
        account(wb, 3, "A2", product="Dumy Fund")

    # Saved in the portal with two spaces: a cell never reads that way.
    known = KnownCodes(products=frozenset({product_key("Dummy  Fund")}))
    (issue,) = run(blank, change, known)
    assert (issue.code, issue.sheet, issue.row) == ("E-219", "Accounts", 3)
    assert issue.message == (
        "Accounts row 3: product 'Dumy Fund' is not in IntelBook. Choose one from the list, or "
        "ask an Admin to add it."
    )
    assert run(blank, change) == []  # the list is not known: not checked


def test_two_pms_summaries_for_one_date(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for row, day in ((2, 1), (3, 2), (4, 1)):
            put(wb, "PMS Summary", row, account_code="A1", as_of_date=date(2026, 12, day),
                product="Dummy Fund", total_value=100)  # fmt: skip

    (issue,) = run(blank, change)
    assert (issue.code, issue.level, issue.row) == ("E-241", "error", 4)
    assert issue.message == (
        "PMS Summary rows 2, 4: two summaries for A1 on 01-Dec-2026. Keep one."
    )


# --- Products & Fees (E-221 to E-224, E-242) --------------------------------------------------


START = date(2026, 4, 1)
FUND = ("A1", product_key("Dummy Fund"), START)


def investment(wb: Workbook, row: int, **extra: Any) -> None:
    values: dict[str, Any] = {
        "account_code": "A1", "product": "Dummy Fund", "start_date": START,
        "effective_from": START,
    }  # fmt: skip
    put(wb, "Products & Fees", row, **{**values, **extra})
    ws = wb["Products & Fees"]
    for cell in ws[row]:
        if "%" in str(ws.cell(1, cell.column).value):
            cell.number_format = "0.00"  # percentage points, as typed


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"end_date": START}, []),
        ({"end_date": date(2026, 3, 31)},
         [("E-222", "End Date", "End Date is before Start Date.")]),
        ({"management_fee_pct": 100, "crest_fee_pct": 0}, []),
        ({"performance_fee_pct": 150},
         [("E-223", "Performance Fee %", "col I: must be between 0 and 100.")]),
        ({"hurdle_pct": -1, "crest_fee_pct": 100.5},
         [("E-223", "Hurdle %", "col J: must be between 0 and 100."),
          ("E-223", "CREST Fee %", "col L: must be between 0 and 100.")]),
    ],
)  # fmt: skip
def test_an_investment_the_commit_would_refuse(
    blank: bytes, values: dict[str, Any], expected: list[tuple[str, str, str]]
) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        investment(wb, 2, **values)

    found = run(blank, change)
    assert all((i.level, i.sheet, i.row) == ("error", "Products & Fees", 2) for i in found)
    assert [
        (i.code, i.column, i.message.removeprefix("Products & Fees row 2").lstrip(": "))
        for i in found
    ] == expected


def test_one_investment_on_two_rows(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        investment(wb, 2)
        investment(wb, 3, start_date=date(2026, 4, 2))  # another investment
        investment(wb, 4, account_code=" a1", product="dummy  FUND")

    first, second = run(blank, change)  # on each of the rows
    assert (first.code, first.level, first.row) == ("E-242", "error", 2)
    assert (second.code, second.row) == ("E-242", 4)
    assert first.message == second.message
    assert first.message == (
        "Products & Fees rows 2, 4: A1 in 'Dummy Fund' from 01-Apr-2026 appears twice. Keep one."
    )


def _changes(
    blank: bytes, known: KnownCodes, kind: str, changed: list[str], **values: Any
) -> list[tuple[str, str]]:
    wb = load_workbook(BytesIO(blank))
    investment(wb, 2, **values)
    investment(wb, 3, **values)  # a second row for it is E-242, never reported here
    out = BytesIO()
    wb.save(out)
    result = read_workbook(out.getvalue(), loader)
    found = investment_changes(result, known, [(2, kind, changed), (3, "added", [])])
    assert all((i.level, i.row) == ("error", 2) for i in found)
    return [(i.code, i.message) for i in found]


def test_only_a_new_investment_needs_an_open_product(blank: bytes) -> None:
    known = KnownCodes(closed_products=frozenset({FUND[1]}))
    assert _changes(blank, known, "added", []) == [
        (
            "E-221",
            "Products & Fees row 2: product 'Dummy Fund' is closed in IntelBook. Ask an Admin "
            "to reopen it, or remove the row.",
        )
    ]
    assert _changes(blank, known, "updated", ["end_date"]) == []
    assert _changes(blank, known, "unchanged", []) == []
    assert _changes(blank, KnownCodes(), "added", []) == []


@pytest.mark.parametrize(
    ("starts", "changed", "effective", "after"),
    [
        (FeeStarts(START), ["management_fee_pct"], START, "01-Apr-2026"),
        (FeeStarts(START), ["high_water_mark"], START, "01-Apr-2026"),
        (FeeStarts(START), ["management_fee_pct"], date(2026, 4, 2), None),
        (FeeStarts(START), ["end_date"], START, None),  # no fee changed
        (FeeStarts(START), ["crest_fee_pct"], START, None),  # CREST has no terms of its own here
        (FeeStarts(None, START), ["crest_fee_pct"], START, "01-Apr-2026"),
        (FeeStarts(None, START), ["management_fee_pct"], START, None),
        (FeeStarts(START, date(2026, 6, 1)), ["management_fee_pct", "crest_fee_pct"], START,
         "01-Jun-2026"),
    ],
)  # fmt: skip
def test_new_fee_terms_start_after_the_current_ones(
    blank: bytes, starts: FeeStarts, changed: list[str], effective: date, after: str | None
) -> None:
    known = KnownCodes(fee_starts={FUND: starts})
    message = (
        f"Products & Fees row 2: Effective From must be after {after}, when the current fee "
        "terms start."
    )
    expected = [("E-224", message)] if after else []
    assert _changes(blank, known, "updated", changed, effective_from=effective) == expected
