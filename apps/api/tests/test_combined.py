"""Returns of several accounts together (PLAN.md §12.3). Pure tests, figures worked by hand."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.analytics.combined import Member, Outcome, Point, calculate
from app.analytics.fees import FeeTerms
from app.analytics.periods import Period
from app.analytics.returns import Flow

NOV, DEC, END = date(2026, 11, 30), date(2026, 12, 15), date(2026, 12, 31)
MONTH = Period("MTD", NOV, END)


def points(values: dict[date, int], invested: dict[date, int] | None = None,
           snapshot: date | None = None) -> dict[date, Point]:  # fmt: skip
    """A point on every day from the first given to the last; a day keeps the value before."""
    out: dict[date, Point] = {}
    day, last = min(values), max(values)
    value, cost = Decimal(0), None
    held = day
    while day <= last:
        if day in values:
            value = Decimal(values[day])
        if invested and day in invested:
            cost, held = Decimal(invested[day]), day
        out[day] = Point(value, cost, False, snapshot or held)
        day += timedelta(days=1)
    return out


def account(values: dict[date, int], **more: object) -> Member:
    invested = more.pop("invested", {min(values): 100})
    held = points(values, invested)  # type: ignore[arg-type]
    return Member(points=held, newest=max(values), **more)  # type: ignore[arg-type]


def one(members: list[Member], period: Period = MONTH, cuts: set[date] | None = None) -> Outcome:
    return calculate(members, [period], cuts or set())[period.code]


def test_two_accounts_are_weighted_by_what_each_started_with() -> None:
    got = one([account({NOV: 100, END: 110}), account({NOV: 300, END: 300})])
    assert (got.value, got.quality) == (Decimal("0.025"), "estimated")  # 10 on 400
    assert (got.start, got.end) == (NOV, END)


def test_recorded_money_is_not_a_return() -> None:
    # 100 grows to 171; 50 paid in on 15 December counts for 16 of 31 days.
    got = one([account({NOV: 100, END: 171}, flows=[Flow(DEC, Decimal(50))])])
    assert got.quality == "insufficient"  # the holdings are older than the money
    held = {**points({NOV: 100, DEC: 100}), **points({DEC: 160, END: 171}, snapshot=DEC)}
    got = one([Member(points=held, newest=END, flows=[Flow(DEC, Decimal(50))])])
    assert got.quality == "exact"
    assert got.value is not None
    assert abs(got.value - Decimal(21) / (100 + Decimal(50) * 16 / 31)) < Decimal("1e-20")


def test_an_account_that_appears_is_new_money_and_no_profit() -> None:
    cuts = {DEC}
    got = one([account({NOV: 100, END: 100}), account({DEC: 900, END: 990})], cuts=cuts)
    # 1 to 15 December: only the first, unchanged. Then 90 gained on 1000.
    assert got.value == Decimal("0.09")


def test_money_newer_than_the_holdings_is_added_on_the_day_another_account_starts() -> None:
    paid = DEC - timedelta(days=1)
    held = {**points({NOV: 100, DEC: 100}), **points({END: 150}, snapshot=END)}
    other = Member(points=held, newest=END, flows=[Flow(paid, Decimal(50))])
    new = account({DEC: 100, END: 150})
    got = one([other, new], cuts={DEC})
    # Nothing to 15 December, then 50 gained on 150 and 100.
    assert (got.value, got.quality) == (Decimal("0.2"), "estimated")
    # A payment without an amount in rupees cannot be added: no figure.
    unknown = Member(points=held, newest=END, flows=[Flow(paid, Decimal(0))], unknown_flows=[paid])
    assert one([unknown, new], cuts={DEC}).value is None
    # Nor can more be taken out than the holdings were worth.
    emptied = Member(points=held, newest=END, flows=[Flow(paid, Decimal(-150))])
    assert one([emptied, new], cuts={DEC}).value is None


def test_money_newer_than_the_holdings_is_added_on_the_day_another_account_closes() -> None:
    paid = DEC - timedelta(days=1)
    held = {**points({NOV: 100, DEC: 100}), **points({END: 150}, snapshot=END)}
    other = Member(points=held, newest=END, flows=[Flow(paid, Decimal(50))])
    got = one([other, account({NOV: 100, DEC: 50}, closed=DEC)], cuts={DEC})
    # 50 lost on 100, and on 100 with 50 there for one day of 15; nothing after.
    assert got.value is not None and got.quality == "estimated"
    assert abs(got.value - Decimal(-50) / (200 + Decimal(50) / 15)) < Decimal("1e-20")


def test_one_account_without_a_value_to_end_on_leaves_no_figure() -> None:
    behind = account({NOV: 100, DEC: 100})
    assert one([account({NOV: 100, END: 110}), behind]).value is None
    pending = Member(points={}, newest=date.min)
    assert one([account({NOV: 100, END: 110}), pending]).value is None


def test_a_closed_account_keeps_its_return_up_to_the_closing() -> None:
    gone = account({NOV: 100, DEC: 0}, closed=DEC, invested={NOV: 100, DEC: 0})
    got = one([gone], Period("MTD", NOV, END), {DEC})
    assert (got.value, got.end) == (Decimal(0), DEC)


def test_crest_fee_comes_off_only_when_every_account_has_terms() -> None:
    year = Period("1Y", date(2025, 12, 31), END)
    charged = FeeTerms(running_pct=Decimal("3.65"))  # 0.01% a day
    a = account({year.start: 100, END: 110}, terms=lambda _: charged)
    got = one([a], year)
    assert got.value == Decimal("0.1") and got.net is not None
    assert got.net == Decimal("1.1") - Decimal("0.0365") - 1
    b = account({year.start: 100, END: 110}, terms=lambda _: None)
    assert one([a, b], year).net is None and one([a, b], year).value == Decimal("0.1")
    assert one([account({year.start: 100, END: 110})], year).net is None


def test_no_fee_leaves_the_return_as_it_is() -> None:
    cuts = {DEC}
    a = account({NOV: 100, DEC: 120, END: 90}, terms=lambda _: FeeTerms())
    got = one([a], cuts=cuts)
    assert got.net is not None and got.value is not None
    assert abs(got.net - got.value) < Decimal("1e-20")


def test_since_inception_starts_at_the_first_holdings() -> None:
    since = Period("SI", DEC, END)
    got = one([account({DEC: 200, END: 220})], since)
    assert (got.value, got.start, got.partial) == (Decimal("0.1"), DEC, False)
    early = Period("FYTD", date(2026, 3, 31), END)
    got = one([account({DEC: 200, END: 220})], early)
    assert (got.value, got.partial) == (Decimal("0.1"), True)


def test_a_holding_sold_before_the_closing_does_not_blank_the_rest() -> None:
    sold = points({NOV: 100, DEC: 0}, {NOV: 100, DEC: 0})
    sold = {day: sold[day] for day in (NOV, DEC)}
    gone = Member(points=sold, newest=END, closed=END)
    got = one([gone, account({NOV: 100, END: 110})], cuts={DEC})
    assert got.value == Decimal("0.1")


def test_money_put_into_an_empty_account_that_then_closes_is_not_lost_quietly() -> None:
    empty = {NOV: Point(Decimal(0), Decimal(0), False, NOV)}
    refunded = Member(points=empty, newest=END, closed=DEC, flows=[Flow(DEC, Decimal(50))])
    assert one([refunded, account({NOV: 100, END: 110})]).value is None
