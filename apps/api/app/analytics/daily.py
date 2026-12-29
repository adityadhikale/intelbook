"""The value of an account on every day (PLAN.md §12.1, §12.3), from its holdings and the prices
of each day. Pure: the same rule as a page uses (`marking.mark`), applied day after day."""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.analytics.marking import MAX_FALL, Marked, Quote, mark, trading_days_after

ONE = timedelta(days=1)


@dataclass(frozen=True)
class DailyLine:
    instrument: uuid.UUID
    currency: str
    quantity: Decimal
    entered: Decimal
    invested: Decimal | None
    advised: bool
    priceable: bool  # False: the entered value always stays


@dataclass(frozen=True)
class Close:
    """The price of one day. `fell_from` is the earlier day it fell sharply from, if it did in
    any source."""

    day: date
    value: Decimal
    origin: uuid.UUID  # the instrument it was loaded for: a merged one keeps its prices
    fell_from: date | None = None


@dataclass(frozen=True)
class Span:
    """The holdings of one snapshot, in force from its date up to and including `until`."""

    since: date
    until: date
    lines: Sequence[DailyLine]


@dataclass(frozen=True)
class DayValue:
    day: date
    value: Decimal
    invested: Decimal | None
    advised_value: Decimal
    advised_invested: Decimal | None
    priced: Decimal
    entered: Decimal
    stale: int


def _invested(lines: Sequence[DailyLine]) -> Decimal | None:
    costs = [x.invested for x in lines]
    return None if None in costs else sum((c for c in costs if c is not None), Decimal(0))


class Calendar:
    """From which day on a price of a day is an old one."""

    def __init__(self, holidays: Collection[date], stale_after: int) -> None:
        self.holidays, self.stale_after = holidays, stale_after
        self._known: dict[date, date] = {}

    def old_from(self, day: date) -> date:
        if day not in self._known:
            on, count = day, 0
            while count <= self.stale_after:
                on += ONE
                count += trading_days_after(on - ONE, on, self.holidays)
            self._known[day] = on
        return self._known[day]


def marks(
    line: DailyLine, since: date, until: date, closes: Sequence[Close], calendar: Calendar
) -> list[tuple[date, Marked]]:
    """How the line is valued, as (from this day on, value), in the order of the days."""
    out = [(since, Marked(line.entered, False))]
    if not line.priceable:
        return out
    first: Decimal | None = None
    before: Close | None = None
    for close in closes[_index(closes, since) : _index(closes, until + ONE)]:
        first = close.value if first is None else first
        fell = close.fell_from is not None and close.fell_from >= since
        if before is not None and before.origin != close.origin:
            fell = fell or close.value < before.value * (1 - MAX_FALL)
        before = close
        found = mark(
            line.entered, line.quantity, line.currency, since, close.day,
            Quote(close.day, close.value), holidays=calendar.holidays,
            stale_after=calendar.stale_after, first=first, fell=fell,
        )  # fmt: skip
        out.append((close.day, found))
        if found.check:
            break  # the entered value stays until the next snapshot
    return out


def _index(closes: Sequence[Close], day: date) -> int:
    """How many of the prices are from before the day."""
    return bisect_right(closes, day - ONE, key=lambda c: c.day)


def _steps(
    span: Span, begin: date, closes: Mapping[uuid.UUID, Sequence[Close]], calendar: Calendar
) -> dict[date, list[Decimal]]:
    """What changes on each day: value, advised value, priced value, number of old prices. What
    changed before `begin` counts on that day."""
    steps: dict[date, list[Decimal]] = defaultdict(lambda: [Decimal(0)] * 4)
    for line in span.lines:
        found_marks = marks(line, span.since, span.until, closes.get(line.instrument, ()), calendar)
        states: list[tuple[date, list[Decimal]]] = []
        for n, (day, found) in enumerate(found_marks):
            worth = found.value
            state = [
                worth, worth if line.advised else Decimal(0),
                worth if found.priced else Decimal(0),
            ]  # fmt: skip
            states.append((day, [*state, Decimal(0)]))
            if found.priced:
                old = calendar.old_from(day)
                if old <= span.until and (n + 1 == len(found_marks) or old < found_marks[n + 1][0]):
                    states.append((old, [*state, Decimal(1)]))
        now = [Decimal(0)] * 4
        for day, state in states:
            step = steps[max(day, begin)]
            for n in range(4):
                step[n] += state[n] - now[n]
            now = state
    return steps


def daily_values(
    spans: Sequence[Span],
    closes: Mapping[uuid.UUID, Sequence[Close]],
    start: date,
    calendar: Calendar,
) -> list[DayValue]:
    """One row for each day from `start` on. `closes` are in the order of the days, from the start
    of the first span on."""
    out: list[DayValue] = []
    for span in spans:
        begin = max(span.since, start)
        if begin > span.until:
            continue
        steps = _steps(span, begin, closes, calendar)
        invested = _invested(span.lines)
        advised = _invested([x for x in span.lines if x.advised])
        total = [Decimal(0)] * 4
        day = begin
        while day <= span.until:
            if day in steps:
                total = [a + b for a, b in zip(total, steps[day], strict=True)]
            out.append(
                DayValue(day, total[0], invested, total[1], advised, total[2],
                         total[0] - total[2], int(total[3]))
            )  # fmt: skip
            day += ONE
    return out
