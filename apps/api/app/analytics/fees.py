"""Returns after fees, estimated from the fee terms (PLAN.md §12.3).

Everything is per unit: one unit is worth 1 on the investment's start date. Money paid in or
out changes the number of units, not the value of one, so it is never taken for a profit.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.analytics.returns import BOUNDARY_TOLERANCE_DAYS, ONE, YEAR_DAYS, ZERO

HUNDRED = Decimal(100)
DAY = timedelta(days=1)


@dataclass(frozen=True)
class FeeTerms:
    """Percentage points, as they are saved."""

    running_pct: Decimal = ZERO  # management and operation fee together
    performance_pct: Decimal = ZERO
    hurdle_pct: Decimal = ZERO
    high_water_mark: bool = False
    catch_up: bool = False
    annual: bool = True  # False: the performance fee is taken on exit only


def _performance_fee(unit: Decimal, base: Decimal, mark: Decimal, hurdle: Decimal,
                     terms: FeeTerms) -> Decimal:  # fmt: skip
    """`hurdle` is what one unit has to earn since `base`, as a fraction."""
    floor = base * (ONE + hurdle)
    if terms.high_water_mark:
        floor = max(mark, floor)
    return terms.performance_pct / HUNDRED * max(ZERO, unit - floor)


def _charge_days(days: Sequence[date], terms: dict[date, FeeTerms]) -> set[date] | None:
    """The valuation days on which the performance fee is really charged and a new count begins:
    31 March, and the last day before the rate of the fee changes. The valuation may be up to 7
    days older. None when a fee is due and there is no such valuation."""
    out: set[date] = set()
    for day, now in terms.items():
        if day == days[-1]:
            changes = False
        else:
            changes = terms[day + DAY].performance_pct != now.performance_pct
        year_end = now.annual and now.performance_pct > 0 and (day.month, day.day) == (3, 31)
        if not changes and not year_end:
            continue
        found = days[bisect_right(days, day) - 1]
        if (day - found).days > BOUNDARY_TOLERANCE_DAYS:
            return None
        out.add(found)
    return out


def net_units(
    days: Sequence[date],
    gross: Sequence[Decimal],
    terms_on: Callable[[date], FeeTerms | None],
) -> list[Decimal] | None:
    """The value of one unit after fees on each valuation day, starting with the investment's
    start date. `gross` holds the return between each two days. Running fee and hurdle count
    day by day, under the terms of each day. The performance fee earned so far is taken off
    every day's figure; see _charge_days() for when it is really charged.

    None when a day has no fee terms, or terms with catch-up, whose formula is not agreed, or
    when a fee is due and there is no valuation to work it out from."""
    if len(gross) != len(days) - 1:
        raise ValueError("There must be one return between each two days")
    terms: dict[date, FeeTerms] = {}
    day = days[0]
    while day < days[-1]:
        day += DAY
        now = terms_on(day)
        if now is None or (now.catch_up and now.performance_pct > 0):
            return None
        terms[day] = now
    charged = _charge_days(days, terms)
    if charged is None:
        return None
    unit = base = mark = ONE
    hurdle = ZERO
    out = [ONE]
    for before, day, change in zip(days, days[1:], gross, strict=False):
        each = [terms[before + timedelta(days=n)] for n in range(1, (day - before).days + 1)]
        running = sum((t.running_pct for t in each), ZERO) / HUNDRED / YEAR_DAYS
        hurdle += sum((t.hurdle_pct for t in each), ZERO) / HUNDRED / YEAR_DAYS
        unit = max(ZERO, unit * (ONE + change - running))
        fee = _performance_fee(unit, base, mark, hurdle, each[-1])
        out.append(unit - fee)
        if day in charged:
            unit -= fee
            base, mark, hurdle = unit, max(mark, unit), ZERO
    return out


def net_return(
    days: Sequence[date], units: Sequence[Decimal], start: date, end: date
) -> Decimal | None:
    """Between two of the valuation days."""
    by_day = dict(zip(days, units, strict=True))
    if start not in by_day or end not in by_day or by_day[start] <= 0:
        return None
    return by_day[end] / by_day[start] - ONE
