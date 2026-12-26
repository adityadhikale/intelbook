"""Return periods and formulas against cases worked out by hand (PLAN.md §12.3, §12.4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import pairwise

import pytest

from app.analytics import periods as p
from app.analytics import returns as r

D = Decimal


@pytest.mark.parametrize(
    ("code", "as_of", "start"),
    [
        ("MTD", date(2026, 12, 26), date(2026, 11, 30)),
        ("QTD", date(2026, 12, 26), date(2026, 9, 30)),
        ("QTD", date(2027, 3, 31), date(2026, 12, 31)),
        ("FYTD", date(2026, 12, 26), date(2026, 3, 31)),
        ("FYTD", date(2027, 3, 31), date(2026, 3, 31)),
        ("FYTD", date(2027, 4, 1), date(2027, 3, 31)),
        ("YTD", date(2026, 12, 26), date(2025, 12, 31)),
        ("1M", date(2026, 3, 31), date(2026, 2, 28)),
        ("3M", date(2026, 1, 15), date(2025, 10, 15)),
        ("6M", date(2026, 6, 30), date(2025, 12, 31)),
        ("1M", date(2026, 6, 30), date(2026, 5, 31)),
        ("1M", date(2026, 2, 28), date(2026, 1, 31)),
        ("1M", date(2026, 6, 29), date(2026, 5, 29)),
        ("1Y", date(2028, 2, 29), date(2027, 2, 28)),
        ("3Y", date(2026, 12, 26), date(2023, 12, 26)),
        ("5Y", date(2026, 12, 26), date(2021, 12, 26)),
    ],
)
def test_where_each_period_starts(code: str, as_of: date, start: date) -> None:
    got = p.period(code, as_of)
    assert (got.code, got.start, got.end) == (code, start, as_of)


def test_indian_years_and_quarters() -> None:
    fy = p.financial_year(2025)
    assert (fy.code, fy.start, fy.end) == ("FY2025-26", date(2025, 3, 31), date(2026, 3, 31))
    assert p.financial_year(2099).code == "FY2099-00"
    quarters = [p.financial_quarter(2025, q) for q in (1, 2, 3, 4)]
    assert quarters[0].start == fy.start and quarters[3].end == fy.end
    assert all(a.end == b.start for a, b in pairwise(quarters))
    assert quarters[3].code == "FY2025-26-Q4"
    cy = p.calendar_year(2026)
    assert (cy.start, cy.end, cy.days) == (date(2025, 12, 31), date(2026, 12, 31), 365)
    with pytest.raises(ValueError):
        p.financial_quarter(2025, 5)


START, END = date(2026, 6, 30), date(2026, 7, 30)  # 30 days


def test_modified_dietz_by_hand() -> None:
    # 100 in after 10 of 30 days: (1165 - 1000 - 100) / (1000 + 100 * 20/30) = 65 / 1066.67
    got = r.modified_dietz(START, END, D(1000), D(1165), [r.Flow(date(2026, 7, 10), D(100))])
    assert got.value is not None and round(got.value, 8) == D("0.06093750")
    assert not got.large_flow
    # 200 out after 15 days: (850 - 1000 + 200) / (1000 - 100) = 50 / 900
    out = r.modified_dietz(START, END, D(1000), D(850), [r.Flow(date(2026, 7, 15), D(-200))])
    assert out.value is not None and round(out.value, 8) == D("0.05555556")


def test_flows_on_the_edges() -> None:
    # The start day's flow is already in the opening value; the end day's earned nothing.
    first = r.modified_dietz(START, END, D(1000), D(1100), [r.Flow(START, D(500))])
    last = r.modified_dietz(START, END, D(1000), D(1200), [r.Flow(END, D(100))])
    after = r.modified_dietz(START, END, D(1000), D(1100), [r.Flow(date(2026, 7, 31), D(9))])
    assert first.value == last.value == after.value == D("0.1")


def test_what_cannot_be_worked_out_and_large_flows() -> None:
    assert r.modified_dietz(START, END, D(0), D(100), []).value is None
    assert r.modified_dietz(START, END, D(-5), D(100), []).value is None
    # 1200 out after one day: 1000 - 1200 * 29/30 is below zero.
    gone = r.modified_dietz(START, END, D(1000), D(10), [r.Flow(date(2026, 7, 1), D(-1200))])
    assert gone.value is None
    half = r.modified_dietz(START, END, D(1000), D(1500), [r.Flow(END, D(500))])
    more = r.modified_dietz(START, END, D(1000), D(1501), [r.Flow(END, D(501))])
    assert (half.large_flow, more.large_flow) == (False, True)
    with pytest.raises(ValueError):
        r.modified_dietz(END, END, D(1), D(1), [])


def test_a_closed_account_ends_at_nothing_with_its_value_paid_out() -> None:
    got = r.modified_dietz(START, END, D(1000), D(0), [r.Flow(END, D(-1050))])
    assert got.value == D("0.05")


def test_estimated_flows_sit_at_the_mid_point() -> None:
    # Invested 800 -> 900: 100 at half weight: (1155 - 1000 - 100) / 1050
    got = r.estimated_dietz(D(1000), D(1155), D(800), D(900))
    assert got.value is not None and round(got.value, 8) == D("0.05238095")


def test_withdrawals_leave_at_market_value() -> None:
    # Half of 1000 (cost 800) sold in a flat market, then a full exit.
    assert r.estimated_dietz(D(1000), D(500), D(800), D(400)).value == 0
    assert r.estimated_dietz(D(1000), D(0), D(800), D(0)).value == 0
    # 10% earned on what stayed: 550 left, 500 out at half weight: 50 / 750
    got = r.estimated_dietz(D(1000), D(550), D(800), D(400)).value
    assert got is not None and round(got, 8) == D("0.06666667")
    assert r.estimated_dietz(D(1000), D(900), D(0), D(-10)).value is None


def test_a_total_loss_is_not_an_exit() -> None:
    # Written down to nothing with the money still invested.
    assert r.estimated_dietz(D(1000), D(0), D(800), D(800)).value == -1
    assert r.estimated_dietz(D(1000), D(1), D(800), D(800)).value == D("-0.999")
    assert r.estimated_dietz(D(1000), D(0), D(800), D(400)).value is None


def test_an_empty_account_without_its_payment_has_no_return() -> None:
    assert r.modified_dietz(START, END, D(1000), D(0), []).value is None
    small = [r.Flow(date(2026, 7, 10), D(-100))]
    assert r.modified_dietz(START, END, D(1000), D(0), small).value is None
    lost = r.modified_dietz(START, END, D(1000), D(0), [r.Flow(END, D(-600))])
    assert lost.value == D("-0.4")


def test_chain_and_annualise() -> None:
    assert r.chain([D("0.10"), D("-0.05"), D("0.02")]) == D("0.0659")
    assert r.chain([]) == 0
    assert r.annualise(D("0.21"), 730) == D("0.1")
    assert r.annualise(D("0.21"), 365) == D("0.21")
    assert r.annualise(D(-1), 800) == -1


def test_benchmark_uses_the_last_trading_day() -> None:
    series = [(date(2026, 7, 29), D(210)), (date(2026, 6, 29), D(200)), (date(2026, 8, 3), D(1))]
    assert r.benchmark_return(series, START, END) == D("0.05")
    assert r.benchmark_return(series, date(2026, 6, 28), END) is None
    assert r.benchmark_return([], START, END) is None


def test_a_benchmark_that_stopped_is_not_a_flat_market() -> None:
    old = [(date(2026, 3, 2), D(200))]
    assert r.benchmark_return(old, START, END) is None
    assert r.benchmark_return([*old, (date(2026, 7, 30), D(220))], START, END) is None
    assert r.benchmark_return([(START, D(200))], START, END) is None
