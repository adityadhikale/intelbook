"""Instrument matching and the checks on matched instruments (PLAN.md §10.6, §11.3, §11.4).

Pure tests: synthetic instruments and real template files, no database. Synthetic data only.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from app.template.matcher import (
    Candidate,
    Index,
    Line,
    Outcome,
    Thresholds,
    account_currencies,
    exact_match,
    fuzzy_key,
    lines_of,
    match_lines,
    wanted,
)
from app.template.reader import ReadResult, read_workbook
from app.template.writer import TemplateRequest, write_template
from tests.test_template_validate import account, base, equity, holder, loader, put

RELIANCE_ISIN = "INE002A01018"
APPLE_ISIN = "US0378331005"


def cand(name: str, asset_class: str = "equity", **kw: Any) -> Candidate:
    return Candidate(id=uuid.uuid4(), name=name, asset_class=asset_class, status="active", **kw)


RELIANCE = cand("Reliance Industries Ltd", isin=RELIANCE_ISIN, exchange="NSE")
HDFC = cand("HDFC Bank Ltd", exchange="NSE")
TATA = cand("Tata Motors Ltd", exchange="NSE")
FUND = cand("HDFC Bank Ltd Flexi Cap Fund", "mutual_fund")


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
    result = read_workbook(out.getvalue(), loader)
    assert not result.errors, [i.message for i in result.errors]
    return result


def run(
    result: ReadResult,
    index: Index | None = None,
    pool: list[Candidate] | None = None,
    thresholds: Thresholds | None = None,
    currencies: dict[str, str] | None = None,
) -> Outcome:
    return match_lines(
        result, lines_of(result), index or Index(), pool or [], thresholds or Thresholds(),
        currencies or {},
    )  # fmt: skip


def codes(outcome: Outcome) -> list[str]:
    return [i.code for i in outcome.issues]


# --- names -----------------------------------------------------------------------------------


def test_fuzzy_key_standardises_limited_and_drops_filler_words() -> None:
    assert fuzzy_key("HDFC Bank Limited") == fuzzy_key("hdfc  bank LTD.") == "hdfc bank ltd"
    assert fuzzy_key("Test Flexi Cap Fund - Direct Plan - Growth Option") == (
        "test flexi cap fund direct growth"
    )
    assert fuzzy_key("Tata & Sons") == "tata and sons"


# --- reading the lines -----------------------------------------------------------------------


def test_lines_carry_the_isin_the_codes_and_the_row_facts(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Reliance", isin=RELIANCE_ISIN, exchange_symbol="reliance", is_listed="N")
        equity(wb, 3, "Bad isin", isin="INE002A0101X")  # malformed: not used for matching
        put(wb, "Global & Offshore", 2, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Apple", isin_or_ticker=APPLE_ISIN, global_type="us_equity",
            quantity=1, invested=1, market_value=1, currency="USD", fx_rate=84)  # fmt: skip
        put(wb, "Global & Offshore", 3, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Apple 2", isin_or_ticker="aapl", global_type="us_equity",
            quantity=1, invested=1, market_value=1, currency="USD", fx_rate=84)  # fmt: skip
        put(wb, "Mutual Funds", 2, account_code="A1", as_of_date=date(2026, 12, 1),
            instrument_name="Some Fund", amfi_code="119551.0", quantity=1, invested=1,
            market_value=1)  # fmt: skip

    lines = {(ln.sheet, ln.row): ln for ln in lines_of(read(blank, change))}
    first = lines[("Equity", 2)]
    assert (first.isin, first.symbol, first.is_listed) == (RELIANCE_ISIN, "RELIANCE", False)
    assert lines[("Equity", 3)].isin is None
    assert lines[("Global & Offshore", 2)].isin == APPLE_ISIN
    assert lines[("Global & Offshore", 3)].symbol == "AAPL"
    assert lines[("Global & Offshore", 2)].currency == "USD"
    assert lines[("Mutual Funds", 2)].amfi == "119551"


def test_wanted_lists_what_to_look_up(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "HDFC Bank Ltd.", isin=RELIANCE_ISIN, exchange_symbol="hdfcbank")

    want = wanted(lines_of(read(blank, change)))
    assert (want.isins, want.symbols, want.amfi, want.names) == (
        {RELIANCE_ISIN}, {"HDFCBANK"}, set(), {"hdfc bank ltd"},
    )  # fmt: skip


def test_the_accounts_sheet_gives_account_currencies(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1", currency="USD")
        account(wb, 3, "A2", currency="INR")

    assert account_currencies(read(blank, change)) == {"A1": "USD", "A2": "INR"}


# --- the exact steps -------------------------------------------------------------------------


def line(
    name: str,
    isin: str | None = None,
    symbol: str | None = None,
    amfi: str | None = None,
    sheet: str = "Equity",
) -> Line:
    return Line(sheet, 2, name, isin, symbol, amfi, None, None, None)  # fmt: skip


def test_isin_comes_before_code_and_code_before_alias() -> None:
    index = Index(
        by_isin={RELIANCE_ISIN: RELIANCE},
        by_symbol={"HDFCBANK": (HDFC,)},
        by_alias={"tata motors": TATA},
    )
    assert exact_match(line("Tata Motors", RELIANCE_ISIN, "HDFCBANK"), index) == (
        "isin", RELIANCE,
    )  # fmt: skip
    assert exact_match(line("Tata Motors", None, "HDFCBANK"), index) == ("code", HDFC)
    assert exact_match(line("TATA  motors."), index) == ("alias", TATA)
    assert exact_match(line("Nobody", None, "NOPE"), index) is None


def test_a_code_is_looked_up_only_in_its_own_column_namespace() -> None:
    stock = cand("Five Hundred Ltd")  # BSE code 500325
    fund = cand("Scheme 500325", "mutual_fund")  # AMFI code 500325
    index = Index(by_symbol={"500325": (stock,)}, by_amfi={"500325": (fund,)})
    assert exact_match(line("x", symbol="500325"), index) == ("code", stock)
    assert exact_match(line("x", amfi="500325", sheet="Mutual Funds"), index) == ("code", fund)
    # An AMFI code never finds a stock, and an Exchange Symbol never finds a scheme.
    assert exact_match(line("x", amfi="500325"), Index(by_symbol={"500325": (stock,)})) is None
    assert exact_match(line("x", symbol="500325"), Index(by_amfi={"500325": (fund,)})) is None


def test_when_a_symbol_is_shared_the_instrument_of_the_sheets_class_is_taken() -> None:
    us = cand("ABC Corp", "us_equity")
    india = cand("ABC Industries Ltd", "equity")
    index = Index(by_symbol={"ABC": (us, india)})
    assert exact_match(line("ABC", symbol="ABC"), index, ["equity", "unlisted_equity"]) == (
        "code", india,
    )  # fmt: skip
    assert (
        exact_match(line("ABC", symbol="ABC", sheet="Global & Offshore"), index, ["us_equity"])[1]
        == us
    )  # type: ignore[index]
    assert exact_match(line("ABC", symbol="ABC"), index, ["mutual_fund"]) == ("code", us)  # first


def test_an_exact_match_raises_no_issue_and_scores_100(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Reliance Industries Limited", isin=RELIANCE_ISIN)

    outcome = run(read(blank, change), Index(by_isin={RELIANCE_ISIN: RELIANCE}))
    assert outcome.issues == []
    (match,) = outcome.matches
    assert (match.status, match.method, match.instrument, match.score) == (
        "matched", "isin", RELIANCE, Decimal(100),
    )  # fmt: skip


def test_an_isin_whose_instrument_has_a_very_different_name_is_d324(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Banana Republic Holdings", isin=RELIANCE_ISIN)

    outcome = run(read(blank, change), Index(by_isin={RELIANCE_ISIN: RELIANCE}))
    assert [(i.code, i.level) for i in outcome.issues] == [("D-324", "decision")]
    assert outcome.issues[0].message == (
        "Equity row 2: ISIN INE002A01018 belongs to 'Reliance Industries Ltd', which looks "
        "very different from 'Banana Republic Holdings'. Confirm it is the same security."
    )
    assert outcome.matches[0].status == "matched"  # still matched: the person confirms


# --- fuzzy -----------------------------------------------------------------------------------


def test_a_close_name_is_suggested_a_near_one_offers_candidates_and_a_far_one_nothing(
    blank: bytes,
) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "HDFC Bank Limited")  # same once standardised: 100
        equity(wb, 3, "Tata Motors")  # 85%: in the candidate band
        equity(wb, 4, "Zomato Foods")  # nothing close

    outcome = run(read(blank, change), pool=[HDFC, TATA, RELIANCE])
    assert codes(outcome) == ["W-320", "D-321", "D-322"]
    suggested, candidates, none = outcome.matches
    assert (suggested.status, suggested.method, suggested.instrument) == (
        "suggested",
        "fuzzy",
        HDFC,
    )
    assert suggested.score == Decimal(100)
    assert candidates.status == "candidates" and candidates.instrument is None
    assert [s.instrument for s in candidates.candidates] == [TATA]
    assert none.status == "none" and none.candidates == ()
    assert outcome.issues[0].level == "warning" and outcome.issues[1].level == "decision"
    assert outcome.issues[0].message == (
        "Equity row 2: 'HDFC Bank Limited' looks like HDFC Bank Ltd (100% match). Confirm it."
    )
    assert outcome.issues[2].message == (
        "Equity row 4: no instrument found for 'Zomato Foods'. Pick an existing one or create "
        "a new one."
    )


def test_a_match_by_name_or_code_whose_isin_differs_from_the_files_is_d324(blank: bytes) -> None:
    other = cand("Tata Motors Ltd", isin="INE155A01022")

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Tata Motors Ltd", isin=RELIANCE_ISIN)  # an ISIN that is not in the master
        equity(wb, 3, "Tata Motors Ltd", as_of_date=date(2026, 11, 1))  # no ISIN in the file

    outcome = run(read(blank, change), Index(by_alias={"tata motors ltd": other}))
    assert [(i.code, i.row) for i in outcome.issues] == [("D-324", 2)]
    assert outcome.issues[0].message == (
        "Equity row 2: the file's ISIN INE002A01018 is not the ISIN of Tata Motors Ltd "
        "(INE155A01022). Confirm it is the same security."
    )


def test_the_thresholds_are_settings(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Tata Motors")

    result = read(blank, change)
    assert codes(run(result, pool=[TATA])) == ["D-321"]
    assert codes(run(result, pool=[TATA], thresholds=Thresholds(auto=80, candidate=60))) == [
        "W-320"
    ]
    assert codes(run(result, pool=[TATA], thresholds=Thresholds(auto=99, candidate=90))) == [
        "D-322"
    ]


def test_only_instruments_of_the_sheets_asset_classes_are_offered(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "HDFC Bank Ltd Flexi Cap Fund")  # exactly the fund's name, on Equity

    outcome = run(read(blank, change), pool=[FUND, HDFC])
    assert outcome.matches[0].instrument != FUND  # a fund is not a candidate for the Equity sheet
    assert FUND not in [s.instrument for s in outcome.matches[0].candidates]


def test_the_best_three_are_offered_best_first(blank: bytes) -> None:
    pool = [cand(f"Acme Holdings {s} Ltd") for s in ("Alpha", "Beta", "Gamma", "Delta")]

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Acme Holdings Epsilon")

    outcome = run(read(blank, change), pool=pool, thresholds=Thresholds(auto=99, candidate=60))
    found = outcome.matches[0].candidates
    assert len(found) == 3
    assert [s.score for s in found] == sorted((s.score for s in found), reverse=True)


def test_the_same_name_twice_is_scored_once(blank: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.template import matcher

    calls: list[str] = []
    real = matcher.process.extract

    def counting(query: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(query)
        return real(query, *args, **kwargs)

    monkeypatch.setattr(matcher.process, "extract", counting)

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "HDFC Bank Limited")
        equity(wb, 3, "hdfc bank ltd.", as_of_date=date(2026, 11, 1))

    outcome = run(read(blank, change), pool=[HDFC])
    assert len(calls) == 1
    assert codes(outcome) == ["W-320", "W-320"]
    assert outcome.matches[0].candidates == outcome.matches[1].candidates


# --- checks on the matched instrument --------------------------------------------------------


def test_an_unverified_or_delisted_instrument_is_w323(blank: bytes) -> None:
    unverified = Candidate(uuid.uuid4(), "Newco Ltd", "equity", "unverified", isin=RELIANCE_ISIN)
    delisted = Candidate(uuid.uuid4(), "Oldco Ltd", "equity", "delisted")

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Newco Ltd", isin=RELIANCE_ISIN)
        equity(wb, 3, "Oldco Ltd")

    outcome = run(
        read(blank, change),
        Index(by_isin={RELIANCE_ISIN: unverified}, by_alias={"oldco ltd": delisted}),
    )
    assert [i.message for i in outcome.issues] == [
        "Equity row 2: Newco Ltd has not been verified yet.",
        "Equity row 3: Oldco Ltd has been delisted.",
    ]


def test_an_instrument_on_the_wrong_sheet_is_w310_with_a_hint(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "HDFC Flexi", isin=RELIANCE_ISIN)

    outcome = run(
        read(blank, change),
        Index(by_isin={RELIANCE_ISIN: cand("HDFC Flexi Cap Fund", "mutual_fund")}),
    )
    assert codes(outcome) == ["W-310"]
    assert outcome.issues[0].message == (
        "Equity row 2: 'HDFC Flexi Cap Fund' is a mutual fund. Did you mean the Mutual Funds sheet?"
    )


def test_a_class_with_no_sheet_gets_no_hint(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Some AIF", isin=RELIANCE_ISIN)

    outcome = run(read(blank, change), Index(by_isin={RELIANCE_ISIN: cand("Some AIF", "aif")}))
    assert outcome.issues[0].message == "Equity row 2: 'Some AIF' is a aif."


def test_a_stock_marked_unlisted_that_is_exchange_listed_is_w311(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Reliance Industries Ltd", isin=RELIANCE_ISIN, is_listed="N")
        equity(wb, 3, "HDFC Bank Ltd", is_listed="Y", as_of_date=date(2026, 11, 1))

    outcome = run(
        read(blank, change),
        Index(by_isin={RELIANCE_ISIN: RELIANCE}, by_alias={"hdfc bank ltd": HDFC}),
    )
    assert [(i.code, i.row) for i in outcome.issues] == [("W-311", 2)]
    assert outcome.issues[0].message == "Equity row 2: Reliance Industries Ltd is listed on NSE."


def test_a_line_currency_that_differs_from_the_account_is_w312(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for row, currency in ((2, "USD"), (3, "INR")):
            put(wb, "Global & Offshore", row, account_code="A1", as_of_date=date(2026, 12, 1),
                instrument_name=f"Thing {row}", global_type="other", quantity=1, invested=1,
                market_value=1, currency=currency, fx_rate=1)  # fmt: skip

    outcome = run(read(blank, change), currencies={"A1": "INR"})
    assert [(i.code, i.row) for i in outcome.issues if i.code == "W-312"] == [("W-312", 2)]
    assert next(i for i in outcome.issues if i.code == "W-312").message == (
        "Global & Offshore row 2: currency USD differs from account currency INR."
    )
    assert "W-312" not in codes(
        run(read(blank, change), currencies={})
    )  # account unknown: no check


def test_a_file_with_too_many_unmatched_names_says_so_instead_of_guessing(
    blank: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.template import matcher

    monkeypatch.setattr(matcher, "MAX_FUZZY_QUERIES", 2)

    def change(wb: Workbook) -> None:
        base(wb)
        for row, name in enumerate(("Aaa Corp", "Bbb Corp", "Ccc Corp", "Ddd Corp"), start=2):
            equity(wb, row, name, as_of_date=date(2026, 12, 1 + row))

    outcome = run(read(blank, change), pool=[HDFC])
    assert codes(outcome) == ["D-322", "D-322", "E-002"]  # the last two are not called "not found"
    assert outcome.issues[-1].level == "error"
    assert "2 lines were not checked" in outcome.issues[-1].message
    assert [m.status for m in outcome.matches] == ["none"] * 4


def test_a_delisted_instrument_is_not_also_reported_as_exchange_listed(blank: bytes) -> None:
    gone = Candidate(uuid.uuid4(), "Oldco Ltd", "equity", "delisted", exchange="NSE")

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Oldco Ltd", is_listed="N")

    assert codes(run(read(blank, change), Index(by_alias={"oldco ltd": gone}))) == ["W-323"]


def test_equal_scores_keep_the_pools_order(blank: bytes) -> None:
    first, second = cand("Acme Alpha Ltd"), cand("Acme Beta Ltd")

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Acme Gamma Ltd")

    outcome = run(
        read(blank, change), pool=[first, second], thresholds=Thresholds(auto=99, candidate=50)
    )
    assert [s.instrument for s in outcome.matches[0].candidates] == [first, second]
