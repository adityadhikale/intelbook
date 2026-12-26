"""One return for one period, from a run of valuations (PLAN.md §12.2 to §12.4)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Literal

from app.analytics.periods import Period
from app.analytics.returns import (
    BOUNDARY_TOLERANCE_DAYS,
    Flow,
    annualise,
    chain,
    estimated_dietz,
    modified_dietz,
)

ANNUALISED = ("1Y", "3Y", "5Y", "SI")  # SI: since inception

Quality = Literal["exact", "estimated", "insufficient"]


@dataclass(frozen=True)
class Valuation:
    day: date
    value: Decimal
    invested: Decimal | None  # None: a line has no cost, so flows cannot be estimated from it
    # Some of the value is an entered one carried forward (no price that day).
    carried: bool = False
    # The day of the holdings it is made from; None: the same day.
    snapshot: date | None = None


@dataclass(frozen=True)
class Result:
    value: Decimal | None  # a fraction; per year for ANNUALISED over more than 365 days
    quality: Quality
    start: date | None = None  # the valuations it was worked out from
    end: date | None = None
    partial: bool = False
    large_flow: bool = False
    # Flows were estimated and invested money changed: a switch at a gain looks like new money,
    # so the estimate is less reliable.
    guessed_flows: bool = False


INSUFFICIENT = Result(None, "insufficient")


def since_inception(valuations: Sequence[Valuation], as_of: date) -> Period | None:
    first = min((v.day for v in valuations), default=None)
    return None if first is None or first >= as_of else Period("SI", first, as_of)


def _at(valuations: Sequence[Valuation], day: date, tolerance: int) -> Valuation | None:
    """The last valuation on or before the day, when it is not too old."""
    found = [v for v in valuations if v.day <= day]
    if not found or found[-1].day < day - timedelta(days=tolerance):
        return None
    return found[-1]


def _closed(valuations: Sequence[Valuation], day: date) -> Valuation | None:
    """The day everything was gone, when it has stayed so: a closed account keeps the return it
    had up to its closing snapshot (§12.4), however long ago that is."""
    closing = None
    for v in valuations:
        if v.day <= day:
            closing = (closing or v) if v.value == 0 else None
    return closing


def window(
    valuations: Sequence[Valuation], period: Period, tolerance: int = BOUNDARY_TOLERANCE_DAYS
) -> tuple[list[Valuation], bool] | None:
    """(the valuations of the period, partial), or None when a boundary has no valuation."""
    ordered = sorted(valuations, key=lambda v: v.day)
    end = _at(ordered, period.end, tolerance)
    if end is None or end.value == 0:
        end = _closed(ordered, period.end) or end
    start = _at(ordered, period.start, tolerance)
    partial = False
    if start is None and period.code == "FYTD" and ordered and ordered[0].day > period.start:
        start, partial = ordered[0], True
    if start is None or end is None or start.day >= end.day:
        return None
    return [v for v in ordered if start.day <= v.day <= end.day], partial


def _settled(valuations: Sequence[Valuation], flows: Sequence[Flow]) -> list[Valuation]:
    """Without the valuations whose holdings are older than a flow already recorded: they miss
    the money that came in, or still hold what was paid out."""
    return [v for v in valuations if not any((v.snapshot or v.day) < f.day <= v.day for f in flows)]


def comparable(value: Decimal | None, result: Result, code: str) -> Decimal | None:
    """A net or benchmark return over the result's dates, per year where the result is."""
    if value is None or result.start is None or result.end is None or code not in ANNUALISED:
        return value
    return annualise(value, (result.end - result.start).days)


def period_return(
    valuations: Sequence[Valuation],
    flows: Sequence[Flow] | None,
    period: Period,
    tolerance: int = BOUNDARY_TOLERANCE_DAYS,
) -> Result:
    """Modified Dietz between the valuations, chain-linked. `flows` is None when the client has
    no cash-flow records: the flows are then estimated from the change in invested money."""
    usable = valuations if flows is None else _settled(valuations, flows)
    found = window(usable, period, tolerance)
    if found is None:
        return INSUFFICIENT
    points, partial = found
    if partial and points[0].day != min(v.day for v in valuations):
        return INSUFFICIENT  # the first valuation waits for its holdings
    if (
        flows is not None
        and any(points[-1].day < x.day <= period.end for x in flows)
        and (points[-1].value == 0)
    ):
        return INSUFFICIENT  # money came in after the closing: it is not closed
    parts: list[Decimal] = []
    large = guessed = False
    for a, b in pairwise(points):
        if flows is not None:
            part = modified_dietz(a.day, b.day, a.value, b.value, flows)
        elif a.invested is None or b.invested is None:
            return INSUFFICIENT
        else:
            part = estimated_dietz(a.value, b.value, a.invested, b.invested)
            guessed = guessed or a.invested != b.invested
        if part.value is None:
            return INSUFFICIENT  # leaving the part out could give a wrong figure
        parts.append(part.value)
        large = large or part.large_flow
    start, end = points[0].day, points[-1].day
    value = chain(parts)
    if period.code in ANNUALISED:
        value = annualise(value, (end - start).days)
    estimated = flows is None or any(p.carried for p in points)
    return Result(value, "estimated" if estimated else "exact", start, end, partial, large, guessed)
