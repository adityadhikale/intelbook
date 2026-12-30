"""Returns of several parts taken together (PLAN.md §12.3): a client, holder, sleeve, product or
asset class is made of accounts or holdings. For each sub-period the gain and the base of every
part are added up, then the sub-periods are chain-linked. A part counts in a sub-period only when
it has a value at both ends, so a new one is new money at its first value and never a profit.
Pure: no database.
"""

from __future__ import annotations

import uuid
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise

from app.analytics.fees import FeeTerms, net_units
from app.analytics.performance import ANNUALISED, Quality
from app.analytics.periods import Period
from app.analytics.returns import (
    BOUNDARY_TOLERANCE_DAYS,
    LARGE_FLOW,
    ONE,
    ZERO,
    Flow,
    annualise,
    chain,
    estimated_flow,
    recorded_flow,
)
from app.analytics.xirr import estimated_xirr

DAY = timedelta(days=1)
ROUNDING = Decimal(1)  # rupees


@dataclass(frozen=True)
class Point:
    value: Decimal
    invested: Decimal | None
    carried: bool  # some of the value is an entered one carried forward
    snapshot: date  # the day of the holdings it is made from
    # How much of the change in invested money so far is only the exchange rate (`restated`).
    fx: Decimal = ZERO


# What the holdings of a day cost in each foreign instrument: (cost in its currency, rate).
Foreign = Mapping[uuid.UUID, tuple[Decimal, Decimal]]


def add_cost(
    into: dict[uuid.UUID, tuple[Decimal, Decimal]], key: uuid.UUID, cost: Decimal, rate: Decimal
) -> None:
    """Add a line to the cost of its instrument. Lines bought at different rates share the
    average rate, weighted by cost."""
    total, at = into.get(key, (ZERO, rate))
    together = total + cost
    into[key] = (together, (total * at + cost * rate) / together if together else rate)


def restated(before: Foreign, now: Foreign) -> Decimal:
    """The change in rupee cost, between one day's holdings and the next, that comes from the
    exchange rate alone: what was held at both, at the difference of the rates. It is not money
    put in or taken out."""
    total = ZERO
    for key, (cost, rate) in now.items():
        if key in before:
            was, old = before[key]
            total += min(cost, was) * (rate - old)
    return total


@dataclass(frozen=True)
class Member:
    """One account or holding. `points` hold the days that were asked for and have a value."""

    points: Mapping[date, Point]
    newest: date  # the last day it has been valued
    closed: date | None = None
    # Recorded money in and out; None: estimated from the change in invested money.
    flows: Sequence[Flow] | None = None
    unknown_flows: Collection[date] = ()  # recorded without an amount in rupees
    # CREST's fee terms of a day. None: no fee is charged, so there is no return after fees.
    terms: Callable[[date], FeeTerms | None] | None = None


@dataclass(frozen=True)
class Outcome:
    value: Decimal | None  # before CREST's fee; per year for ANNUALISED over more than a year
    net: Decimal | None  # after CREST's fee
    quality: Quality
    start: date | None = None
    end: date | None = None
    partial: bool = False
    large_flow: bool = False
    guessed_flows: bool = False
    xirr: Decimal | None = None  # money-weighted, before CREST's fee; estimated


NOTHING = Outcome(None, None, "insufficient")


@dataclass(frozen=True)
class _Part:
    """One member between two days. `gain` is None when it cannot be worked out."""

    gain: Decimal | None
    base: Decimal
    opening: Decimal
    net: Decimal
    estimated: bool
    guessed: bool
    closing: Decimal = ZERO
    flows: tuple[tuple[date, Decimal], ...] = ()  # money in (+) and out, on its days


def _part(member: Member, start: date, end: date) -> _Part | None:
    a, b = member.points.get(start), member.points.get(end)
    if a is None or b is None:
        return None
    estimated = a.carried or b.carried or member.flows is None
    guessed = False
    flow: tuple[Decimal, Decimal] | None = (ZERO, ZERO)
    if member.flows is not None:
        if any(start < day <= end for day in member.unknown_flows):
            flow = None
        else:
            flow = recorded_flow(start, end, a.value, b.value, member.flows)
    elif a.snapshot != b.snapshot:  # the same holdings at both ends: nothing moved
        if a.invested is None or b.invested is None:
            flow = None
        else:
            after = b.invested - (b.fx - a.fx)
            # Stored amounts are rounded, so a tiny change is none; but everything sold is.
            if b.invested and abs(after - a.invested) < ROUNDING:
                after = a.invested
            flow = estimated_flow(a.value, b.value, a.invested, after)
            guessed = a.invested != after
    if flow is None:
        return _Part(None, ZERO, a.value, ZERO, estimated, guessed)
    net, weighted = flow
    base = a.value + weighted
    if member.flows is not None:
        dated = tuple((f.day, f.amount) for f in member.flows if start < f.day <= end)
    else:  # estimated money moves half way between the two days
        dated = ((start + (end - start) / 2, net),) if net else ()
    return _Part(b.value - a.value - net, base, a.value, net, estimated, guessed, b.value, dated)


def _settled(member: Member, day: date) -> bool:
    """False when the day's holdings are older than money already recorded: they miss what came
    in, or still hold what was paid out."""
    point = member.points.get(day)
    if point is None or member.flows is None:
        return True
    return not any(point.snapshot < f.day <= day for f in member.flows)


def _with_money(
    members: Sequence[Member], days: Collection[date]
) -> tuple[list[Member], set[date]]:
    """For the days on which a member starts or closes, which cannot be dropped: holdings older
    than recorded money get that money added to their value, or taken from it, and count as
    estimated. (the members so changed, the days that can be used). A day stays unusable when a
    payment has no amount in rupees, or took out more than the holdings were worth."""
    changes: list[dict[date, Point]] = [{} for _ in members]
    usable: set[date] = set()
    for day in days:
        found: list[tuple[int, Point]] = []
        for i, member in enumerate(members):
            if _settled(member, day):
                continue
            point = member.points[day]
            later = [f.amount for f in member.flows or () if point.snapshot < f.day <= day]
            value = point.value + sum(later, ZERO)
            if value < 0 or any(point.snapshot < d <= day for d in member.unknown_flows):
                break
            found.append((i, replace(point, value=value, carried=True, snapshot=day)))
        else:
            usable.add(day)
            for i, changed in found:
                changes[i][day] = changed
    return [
        replace(m, points={**m.points, **own}) if own else m
        for m, own in zip(members, changes, strict=True)
    ], usable


def _ratio(part: _Part) -> Decimal | None:
    """One member's own return between two days, for the fee count."""
    if part.gain is None:
        return None
    if part.opening == 0 and part.base == 0 and part.gain == 0:
        return ZERO
    if part.opening <= 0 or part.base <= 0:
        return None
    return part.gain / part.base


def _units(
    member: Member, days: Sequence[date], parts: Sequence[_Part | None]
) -> dict[date, Decimal]:
    """The value after fees of one unit on each day, from the day on which the count can start:
    after the last day without terms or without a return."""
    terms = member.terms
    if terms is None:
        return {}
    have = [i for i, day in enumerate(days) if day in member.points]
    if not have:
        return {}
    first, last = have[0], have[-1]
    start = last
    while start > first:
        part = parts[start - 1]
        if part is None or _ratio(part) is None:
            break
        day = days[start]
        usable = True
        while day > days[start - 1]:
            now = terms(day)
            if now is None or (now.catch_up and now.performance_pct > 0):
                usable = False
                break
            day -= DAY
        if not usable:
            break
        start -= 1
    if start == last:
        return {}
    run = days[start : last + 1]
    gross = [r for p in parts[start:last] if p is not None and (r := _ratio(p)) is not None]
    units = net_units(run, gross, terms)
    return {} if units is None else dict(zip(run, units, strict=True))


def _end(members: Sequence[Member], period: Period, tolerance: int) -> tuple[date, bool] | None:
    """(the last day that can end the period, everything has been closed)."""
    open_ones = [m.newest for m in members if m.closed is None or m.closed > period.end]
    if open_ones:
        # The one whose values are oldest: one not yet worked out must not silently drop out.
        last = min([period.end, *open_ones])
        return (last, False) if last >= period.end - timedelta(days=tolerance) else None
    closings = [m.closed for m in members if m.closed is not None]
    return (max(closings), True) if closings else None


def _bounds(
    members: Sequence[Member], period: Period, tolerance: int, first: date
) -> tuple[date, date, bool] | None:
    """(start, end, partial) of a period: each boundary is its own day, or one up to `tolerance`
    days older that has a settled value."""

    def usable(day: date) -> bool:
        return any(day in m.points for m in members) and all(_settled(m, day) for m in members)

    def near(day: date) -> date | None:
        return next((d for n in range(tolerance + 1) if usable(d := day - timedelta(days=n))), None)

    found = _end(members, period, tolerance)
    if found is None:
        return None
    last, closed = found
    end = last if closed and usable(last) else near(last)
    if end is None or (not closed and end < period.end - timedelta(days=tolerance)):
        return None
    start, partial = near(period.start), False
    if start is None and period.code in ("FYTD", "SI") and first > period.start and usable(first):
        start, partial = first, period.code == "FYTD"
    if start is None or start >= end:
        return None
    # Money paid in or out after the closing: it is not closed (§12.4).
    if any(
        m.closed is not None and any(m.closed < f.day <= period.end for f in m.flows or ())
        for m in members
    ):
        return None
    return start, end, partial


def calculate(
    members: Sequence[Member],
    periods: Sequence[Period],
    cuts: Collection[date],
    tolerance: int = BOUNDARY_TOLERANCE_DAYS,
) -> dict[str, Outcome]:
    """One outcome for each period. `cuts` are the days that divide a period (month ends, days
    of holdings and closings). The points of the members must hold those days, and each period's
    boundaries with the `tolerance` days before them."""
    out = {p.code: NOTHING for p in periods}
    first = min((min(m.points) for m in members if m.points), default=None)
    if first is None:
        return out
    bounds = {
        p.code: found
        for p in periods
        if (found := _bounds(members, p, tolerance, first)) is not None
    }
    if not bounds:
        return out
    ends = {day for start, end, _ in bounds.values() for day in (start, end)}
    turns = {m.closed for m in members if m.closed} | {min(m.points) for m in members if m.points}
    # Boundaries were chosen from the values as they are; only days inside a period change.
    members, forced = _with_money(members, turns & set(cuts))
    days = sorted(ends | forced | {d for d in cuts if all(_settled(m, d) for m in members)})
    parts = [[_part(m, a, b) for a, b in pairwise(days)] for m in members]
    units = [_units(m, days, p) for m, p in zip(members, parts, strict=True)]
    for period in periods:
        if period.code not in bounds:
            continue
        start, end, partial = bounds[period.code]
        out[period.code] = _period(
            members, days, parts, units,
            bisect_left(days, start), bisect_right(days, end) - 1, period.code, partial,
        )  # fmt: skip
    return out


def _lost(member: Member, a: date, b: date) -> bool:
    """True when a part of the member's own history would fall out between two days: it closed
    in between, or it started in between and has a value at the end."""
    points = member.points
    if member.closed is not None and a < member.closed <= b:
        # One already worth nothing (a holding sold earlier) has nothing to lose.
        if a not in points or b in points:
            return False
        return points[a].value != 0 or any(a < f.day <= b for f in member.flows or ())
    return b in points and a < min(points) < b


def _period(
    members: Sequence[Member],
    days: Sequence[date],
    parts: Sequence[Sequence[_Part | None]],
    units: Sequence[Mapping[date, Decimal]],
    low: int,
    high: int,
    code: str,
    partial: bool,
) -> Outcome:
    gross: list[Decimal] = []
    net: list[Decimal] | None = []
    estimated = large = guessed = False
    # What the money did, for XIRR: paid in is negative.
    cash: dict[date, Decimal] = defaultdict(lambda: ZERO)
    closing = ZERO
    for i in range(low, high):
        a, b = days[i], days[i + 1]
        gain = base = opening = moved = after = ZERO
        counted = charged = False
        fees_known = True
        held = after_held = ZERO
        for member, own, unit in zip(members, parts, units, strict=True):
            part = own[i]
            if part is None:
                if _lost(member, a, b):
                    return NOTHING  # its closing or first day could not be used
                continue
            if part.gain is None:
                return NOTHING  # leaving one out could give a wrong figure
            if part.opening == 0 and part.base == 0 and part.gain == 0:
                continue  # nothing in it
            counted = True
            held += part.opening
            after_held += part.closing
            for day, amount in part.flows:
                cash[day] -= amount
            gain += part.gain
            base += part.base
            opening += part.opening
            moved += part.net
            estimated = estimated or part.estimated
            guessed = guessed or part.guessed
            if member.terms is None or a not in unit or b not in unit or unit[a] <= 0:
                fees_known = False
            else:
                charged = True
                after += (unit[b] / unit[a] - ONE) * part.base
        # What is there now and was not at the end of the last stretch is money put in.
        cash[a] -= held - closing
        closing = after_held
        if not counted:
            continue  # nothing was held
        if opening <= 0 or base <= 0:
            return NOTHING
        gross.append(gain / base)
        large = large or abs(moved) > LARGE_FLOW * opening
        if net is not None and fees_known and charged:
            net.append(after / base)
        else:
            net = None
    if not gross:
        return NOTHING
    start, end = days[low], days[high]
    cash[end] += closing
    value = chain(gross)
    after_fees = None if net is None else chain(net)
    if code in ANNUALISED:
        span = (end - start).days
        value = annualise(value, span)
        after_fees = None if after_fees is None else annualise(after_fees, span)
    return Outcome(
        value, after_fees, "estimated" if estimated else "exact",
        start, end, partial, large, guessed, estimated_xirr(cash),
    )  # fmt: skip
