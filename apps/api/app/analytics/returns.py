"""The return formulas of PLAN.md §12.3. Returns are fractions here (0.1234 = 12.34%), as they
are stored (§12.5)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

ZERO = Decimal(0)
ONE = Decimal(1)
HALF = Decimal("0.5")
YEAR_DAYS = 365
# How old a valuation or a benchmark value may be at the start or end of a period.
BOUNDARY_TOLERANCE_DAYS = 7
LARGE_FLOW = Decimal("0.5")  # of the opening value (§12.4)


@dataclass(frozen=True)
class Flow:
    """Money in (+) or out (-) of the portfolio from outside, at the end of its day."""

    day: date
    amount: Decimal


@dataclass(frozen=True)
class SubReturn:
    value: Decimal | None  # None: it cannot be worked out (§12.4)
    large_flow: bool = False


def _dietz(opening: Decimal, closing: Decimal, net: Decimal, weighted: Decimal) -> SubReturn:
    base = opening + weighted
    if opening <= 0 or base <= 0:
        return SubReturn(None)
    return SubReturn((closing - opening - net) / base, abs(net) > LARGE_FLOW * opening)


def recorded_flow(
    start: date, end: date, opening: Decimal, closing: Decimal, flows: Iterable[Flow]
) -> tuple[Decimal, Decimal] | None:
    """(net, weighted by the days each was there) of the recorded flows between two valuations.
    The opening value already holds the start day's flows, so only later ones count. None when
    everything is gone but the payment out is not recorded, or only a small part of it."""
    days = Decimal((end - start).days)
    net = weighted = ZERO
    for flow in flows:
        if start < flow.day <= end:
            net += flow.amount
            weighted += flow.amount * (end - flow.day).days / days
    if closing == 0 and -net < opening * HALF:
        return None
    return net, weighted


def modified_dietz(
    start: date, end: date, opening: Decimal, closing: Decimal, flows: Iterable[Flow]
) -> SubReturn:
    """The return between two valuations."""
    if end <= start:
        raise ValueError("The end must be after the start")
    found = recorded_flow(start, end, opening, closing, flows)
    return SubReturn(None) if found is None else _dietz(opening, closing, *found)


def estimated_flow(
    opening: Decimal, closing: Decimal, invested_before: Decimal, invested_after: Decimal
) -> tuple[Decimal, Decimal] | None:
    """(net, weighted) from the change in invested money, taken at the mid-point.

    Invested money falls by what the sold part had cost, but what left was its market value:
    a withdrawal is therefore scaled by opening value over cost. A full exit (nothing invested
    any more) takes out the whole value; a value of 0 with the money still invested is a loss."""
    net = invested_after - invested_before
    if closing == 0 and net < 0 < invested_after:
        return None  # partly sold and partly lost: the two cannot be told apart
    if net < 0:
        if invested_before <= 0:
            return None
        net = net * opening / invested_before
    return net, net * HALF


def estimated_dietz(
    opening: Decimal, closing: Decimal, invested_before: Decimal, invested_after: Decimal
) -> SubReturn:
    """Without a Cash Flows sheet: the result is always labelled `estimated`."""
    found = estimated_flow(opening, closing, invested_before, invested_after)
    return SubReturn(None) if found is None else _dietz(opening, closing, *found)


def chain(returns: Sequence[Decimal]) -> Decimal:
    total = ONE
    for value in returns:
        total *= ONE + value
    return total - ONE


def annualise(value: Decimal, days: int) -> Decimal:
    """Per year, only for more than 365 days; a loss of everything stays -100%."""
    if days <= YEAR_DAYS:
        return value
    if value <= -ONE:
        return -ONE
    return (ONE + value) ** (Decimal(YEAR_DAYS) / Decimal(days)) - ONE


def benchmark_return(
    values: Iterable[tuple[date, Decimal]],
    start: date,
    end: date,
    tolerance: int = BOUNDARY_TOLERANCE_DAYS,
) -> Decimal | None:
    """Between the last values on or before each date. None when one is missing or too old: a
    series that stopped must not look like a flat market."""
    ordered = sorted(values)

    def at(day: date) -> Decimal | None:
        found = [(d, v) for d, v in ordered if d <= day]
        if not found or found[-1][0] < day - timedelta(days=tolerance):
            return None
        return found[-1][1]

    first, last = at(start), at(end)
    if first is None or last is None or first <= 0:
        return None
    return last / first - ONE
