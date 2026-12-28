"""Period returns, returns after fees and marked values, by hand (PLAN.md §12.1 to §12.4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.analytics import fees as f
from app.analytics import marking as m
from app.analytics.performance import (
    Result,
    Valuation,
    comparable,
    period_return,
    since_inception,
)
from app.analytics.periods import Period, financial_quarter, period
from app.analytics.returns import Flow

D = Decimal


def _v(day: date, value: str, invested: str | None = "100", carried: bool = False) -> Valuation:
    return Valuation(day, D(value), None if invested is None else D(invested), carried)


JUN, JUL, AUG = date(2026, 6, 30), date(2026, 7, 31), date(2026, 8, 31)
POINTS = [_v(AUG, "121"), _v(JUN, "100"), _v(JUL, "110")]
TWO = Period("X", JUN, AUG)


def test_the_parts_are_chained() -> None:
    got = period_return(POINTS, [], TWO)
    assert got == Result(D("0.21"), "exact", JUN, AUG)
    # 11 paid in on the last day: the second part is (121 - 110 - 11) / 110 = 0
    got = period_return(POINTS, [Flow(AUG, D(11))], TWO)
    assert got.value == D("0.1")


def test_without_cash_flows_it_is_an_estimate() -> None:
    got = period_return(POINTS, None, TWO)
    assert (got.value, got.quality) == (D("0.21"), "estimated")
    carried = [*POINTS[:2], _v(JUL, "110", carried=True)]
    assert period_return(carried, [], TWO).quality == "estimated"
    unknown = [*POINTS[:2], _v(JUL, "110", None)]
    assert period_return(unknown, None, TWO).quality == "insufficient"
    assert period_return(unknown, [], TWO).quality == "exact"


def test_changed_invested_money_is_a_caution() -> None:
    moved = [_v(JUN, "1000", "800"), _v(AUG, "1000", "1000")]
    got = period_return(moved, None, TWO)
    assert got.quality == "estimated" and got.guessed_flows
    assert not period_return(moved, [], TWO).guessed_flows
    assert not period_return(POINTS, None, TWO).guessed_flows


def test_a_flow_waits_for_the_holdings_that_show_it() -> None:
    snap = date(2026, 8, 15)
    points = [
        Valuation(JUN, D(1000), None),
        Valuation(JUL, D(1000), None, snapshot=JUN),  # does not hold the deposit yet
        Valuation(snap, D(1100), None),
        Valuation(AUG, D(1100), None, snapshot=snap),
    ]
    paid = [Flow(date(2026, 7, 10), D(100))]
    assert period_return(points[:2], paid, Period("X", JUN, JUL)).quality == "insufficient"
    assert period_return(points, paid, Period("X", JUL, AUG)).quality == "insufficient"
    whole = period_return(points, paid, TWO)
    assert whole.value == 0 and whole.quality == "exact"
    # On the day of the holdings it is in them.
    assert period_return(points, [Flow(snap, D(100))], TWO).value == 0


def test_a_boundary_may_be_seven_days_old() -> None:
    assert period_return(POINTS, [], Period("X", date(2026, 7, 7), AUG)).start == JUN
    assert period_return(POINTS, [], Period("X", date(2026, 7, 8), AUG)).value is None
    assert period_return(POINTS, [], Period("X", JUN, date(2026, 9, 7))).end == AUG
    assert period_return(POINTS, [], Period("X", JUN, date(2026, 9, 8))).value is None
    assert period_return([], [], TWO).value is None
    assert period_return(POINTS[1:2], [], TWO).value is None


def test_partial_is_for_the_financial_year_to_date_only() -> None:
    got = period_return(POINTS, [], period("FYTD", AUG))
    assert (got.value, got.partial, got.start) == (D("0.21"), True, JUN)
    assert period_return(POINTS, [], period("YTD", AUG)).quality == "insufficient"
    assert period_return(POINTS, [], financial_quarter(2026, 1)).quality == "insufficient"
    # An old valuation before 1 April is not a first valuation after it.
    old = [_v(date(2026, 2, 28), "90"), *POINTS]
    assert period_return(old, [], period("FYTD", AUG)).quality == "insufficient"


def test_one_missing_part_leaves_no_result() -> None:
    empty = [_v(JUN, "100"), _v(JUL, "0"), _v(AUG, "50")]
    assert period_return(empty, [Flow(JUL, D(-100))], TWO).quality == "insufficient"


def test_a_closed_account_keeps_its_return() -> None:
    points = [_v(date(2026, 3, 31), "1000"), _v(JUL, "0")]
    out = [Flow(JUL, D(-1050))]
    for as_of in (JUL, AUG, date(2026, 12, 26)):
        got = period_return(points, out, period("FYTD", as_of))
        assert (got.value, got.end) == (D("0.05"), JUL)
    assert period_return([*points, _v(AUG, "0")], out, period("FYTD", AUG)).value == D("0.05")
    # Closed before the period began, or money that came in again: no result.
    assert period_return(points, out, Period("X", JUL, AUG)).value is None
    again = [*out, Flow(date(2026, 8, 10), D(500))]
    assert period_return(points, again, period("FYTD", AUG)).value is None


def test_net_and_benchmark_are_per_year_when_the_return_is() -> None:
    result = Result(D("0.1"), "exact", date(2024, 12, 31), date(2026, 12, 31))
    assert comparable(D("0.21"), result, "SI") == D("0.1")
    assert comparable(D("0.21"), result, "X") == D("0.21")
    assert comparable(None, result, "SI") is None


def test_since_inception_is_per_year_after_a_year() -> None:
    start, end = date(2024, 12, 31), date(2026, 12, 31)
    points = [_v(start, "100"), _v(end, "121")]
    si = since_inception(points, end)
    assert si is not None
    assert period_return(points, [], si).value == D("0.1")
    assert period_return(points, [], Period("X", start, end)).value == D("0.21")
    assert since_inception(points, start) is None and since_inception([], end) is None


# --- fees --------------------------------------------------------------------------------------

APR, MAR, NEXT = date(2025, 4, 1), date(2026, 3, 31), date(2027, 3, 31)


def _units(
    gross: list[str], terms: f.FeeTerms | None, days: list[date] | None = None
) -> list[Decimal] | None:
    return f.net_units(
        days or [date(2025, 3, 31), MAR, NEXT], [D(g) for g in gross], lambda _: terms
    )


def test_the_running_fee_accrues_by_day() -> None:
    assert _units(["0.10", "0"], f.FeeTerms(running_pct=D(2))) == [D(1), D("1.08"), D("1.0584")]


def test_a_new_fee_counts_from_its_first_day() -> None:
    def terms(day: date) -> f.FeeTerms:
        return f.FeeTerms(running_pct=D(2) if day < date(2026, 4, 1) else D(1))

    def later(day: date) -> f.FeeTerms:
        return f.FeeTerms(running_pct=D(2) if day < date(2026, 4, 15) else D(1))

    april = [MAR, date(2026, 4, 30)]
    got = f.net_units(april, [D(0)], terms)
    assert got is not None and round(got[1], 10) == round(1 - D(30) / 36500, 10)
    # 14 days at 2% and 16 days at 1%
    got = f.net_units(april, [D(0)], later)
    assert got is not None and round(got[1], 10) == round(1 - D(44) / 36500, 10)
    assert f.net_units(april, [D(0)], lambda d: None if d.day == 9 else f.FeeTerms()) is None


def test_every_fee_together() -> None:
    days = [date(2025, 3, 31), MAR, NEXT, date(2028, 3, 31)]  # the last year has 366 days
    terms = f.FeeTerms(D("1.5"), D(20), D(8), high_water_mark=True)
    got = _units(["0.30", "-0.10", "0.40"], terms, days)
    assert got is not None
    assert [round(u, 6) for u in got] == [1, D("1.244"), D("1.10094"), D("1.468605")]


def test_the_performance_fee_is_over_the_hurdle() -> None:
    # 20% of (1.20 - 1.10) = 0.02; next year from 1.18: 1.298 is exactly the hurdle.
    terms = f.FeeTerms(performance_pct=D(20), hurdle_pct=D(10))
    assert _units(["0.20", "0.10"], terms) == [D(1), D("1.18"), D("1.298")]


def test_the_high_water_mark_stops_a_second_fee_on_the_same_gain() -> None:
    days = [date(2025, 3, 31), MAR, NEXT, date(2028, 3, 31)]
    with_mark = f.FeeTerms(performance_pct=D(20), high_water_mark=True)
    without = f.FeeTerms(performance_pct=D(20))
    # 1 -> 0.5 -> 1: back where it began. Only without the mark is 20% of 0.5 charged.
    assert _units(["-0.5", "1", "0"], with_mark, days) == [D(1), D("0.5"), D(1), D(1)]
    assert _units(["-0.5", "1", "0"], without, days) == [D(1), D("0.5"), D("0.9"), D("0.9")]


def test_the_year_ends_on_31_march_or_up_to_seven_days_before() -> None:
    terms = f.FeeTerms(performance_pct=D(20))
    start, end = date(2025, 12, 31), date(2026, 4, 30)
    fall = D(1) / D("1.2") - 1
    for close in (MAR, date(2026, 3, 24)):
        units = f.net_units([start, close, end], [D("0.2"), fall], lambda _: terms)
        # 0.04 is charged on 1.2, and 1.16 falls by a sixth.
        assert units is not None and round(units[2], 8) == D("0.96666667")
    early = [start, date(2026, 3, 23), end]
    assert f.net_units(early, [D("0.2"), fall], lambda _: terms) is None
    # Nothing is due on 31 March: no valuation is needed.
    for free in (f.FeeTerms(running_pct=D(1)), f.FeeTerms(performance_pct=D(20), annual=False)):
        assert f.net_units(early, [D("0.2"), fall], lambda _, t=free: t) is not None


DEC = date(2025, 12, 31)


def _changing(old: f.FeeTerms, new: f.FeeTerms, middle: date = DEC) -> list[Decimal] | None:
    """1 -> 1.2 -> 1.2 over a year, with new terms from 1 January."""
    days = [date(2025, 3, 31), middle, MAR]
    return f.net_units(days, [D("0.2"), D(0)], lambda d: old if d <= DEC else new)


def test_a_new_performance_rate_does_not_reach_back() -> None:
    old, new = f.FeeTerms(performance_pct=D(20)), f.FeeTerms(performance_pct=D(10))
    assert _changing(old, new) == [D(1), D("1.16"), D("1.16")]
    # A first performance fee takes nothing from what was earned before it.
    assert _changing(f.FeeTerms(), old) == [D(1), D("1.2"), D("1.2")]
    assert _changing(old, new, date(2025, 12, 1)) is None  # no valuation near the change


def test_the_hurdle_counts_day_by_day() -> None:
    old = f.FeeTerms(performance_pct=D(20), hurdle_pct=D(8))
    new = f.FeeTerms(performance_pct=D(20), hurdle_pct=D(12))
    got = _changing(old, new)
    # 275 days at 8% and 90 at 12%
    due = D(20) / 100 * (D("0.2") - (275 * D("0.08") + 90 * D("0.12")) / 365)
    assert got is not None and round(got[2], 12) == round(D("1.2") - due, 12)


def test_the_fee_is_accrued_before_it_is_charged() -> None:
    # Half way 1.2 shows 0.04 of fee; falling back to 1.0 by March gives it back.
    days = [date(2025, 3, 31), date(2025, 9, 30), MAR]
    terms = f.FeeTerms(performance_pct=D(20))
    units = f.net_units(days, [D("0.2"), D(1) / D("1.2") - 1], lambda _: terms)
    assert units is not None and units[1] == D("1.16") and round(units[2], 12) == 1


def test_on_exit_the_year_end_changes_nothing() -> None:
    terms = f.FeeTerms(performance_pct=D(20), annual=False)
    assert _units(["0.5", "0"], terms) == [D(1), D("1.4"), D("1.4")]
    assert _units(["0.5", "-0.33333333333333333333333333"], terms) is not None
    back = _units(["0.5", "-0.33333333333333333333333333"], terms)
    assert back is not None and round(back[2], 12) == 1


def test_no_terms_or_catch_up_means_no_net_return() -> None:
    assert _units(["0.1", "0.1"], None) is None
    assert _units(["0.1", "0.1"], f.FeeTerms(performance_pct=D(20), catch_up=True)) is None
    assert _units(["0.1", "0.1"], f.FeeTerms(running_pct=D(1), catch_up=True)) is not None


def test_net_return_between_two_days() -> None:
    days, units = [APR, MAR, NEXT], [D(1), D("1.18"), D("1.298")]
    assert f.net_return(days, units, MAR, NEXT) == D("0.1")
    assert f.net_return(days, units, JUN, NEXT) is None


# --- marked values ----------------------------------------------------------------------------

SNAP, ON = date(2026, 12, 18), date(2026, 12, 25)  # both Fridays


def _mark(price: m.Quote | None, currency: str = "INR", rate: m.Quote | None = None,
          holidays: tuple[date, ...] = (), on: date = ON) -> m.Marked:  # fmt: skip
    return m.mark(D(900), D(10), currency, SNAP, on, price, rate, holidays)


def test_a_price_from_the_snapshot_day_on_is_used() -> None:
    assert _mark(m.Quote(ON, D(95))) == m.Marked(D(950), True, ON, False)
    assert _mark(m.Quote(SNAP, D(95))).priced
    assert _mark(m.Quote(date(2026, 12, 17), D(95))) == m.Marked(D(900), False)
    assert _mark(None) == m.Marked(D(900), False)


def test_foreign_holdings_need_a_rate() -> None:
    price = m.Quote(ON, D(2))
    assert _mark(price, "USD") == m.Marked(D(900), False)
    assert _mark(price, "USD", m.Quote(SNAP, D("90.5"))).value == D(1810)
    # A rate from before the holdings is older than the entered value.
    assert _mark(price, "USD", m.Quote(date(2026, 12, 17), D(83))) == m.Marked(D(900), False)
    later = date(2026, 12, 28)
    got = _mark(m.Quote(later, D(2)), "USD", m.Quote(SNAP, D(90)), on=later)
    assert got.stale and got.rate_date == SNAP


def test_stale_after_five_trading_days() -> None:
    later = date(2026, 12, 28)  # Monday, the sixth trading day after the 18th
    price = m.Quote(SNAP, D(95))
    assert not _mark(price).stale
    assert _mark(price, on=later).stale
    assert not _mark(price, on=later, holidays=(ON,)).stale


def _track(first: str, last: str, *, fell: bool = False) -> m.Marked:
    price = m.Quote(ON, D(last))
    return m.mark(D(1000), D(10), "INR", SNAP, ON, price, first=D(first), fell=fell)


def test_a_sharp_fall_keeps_the_entered_value() -> None:
    assert _track("100", "95").value == D(950)
    split = _track("100", "50", fell=True)
    assert (split.value, split.priced, split.check) == (D(1000), False, True)
    # The split came before the first price that was loaded.
    assert _track("50", "51").check
    assert not _track("80", "81").check  # exactly 20% is still a market move
    # Cash-like and written-off lines have nothing to compare with.
    zero = m.mark(D(0), D(0), "INR", SNAP, ON, m.Quote(ON, D(5)), first=D(5))
    assert (zero.value, zero.check) == (D(0), False)


def test_a_far_away_day_takes_no_time() -> None:
    assert m.trading_days_after(SNAP, date(9999, 12, 31), limit=6) == 6
    assert _mark(m.Quote(ON, D(95)), on=date(9999, 12, 31)).stale


def test_nothing_from_the_future() -> None:
    with pytest.raises(ValueError):
        _mark(m.Quote(date(2026, 12, 26), D(1)))
