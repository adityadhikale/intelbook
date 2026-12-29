"""The value of an account on every day (PLAN.md §12.1, §12.3). Pure tests, made-up figures."""

from __future__ import annotations

import random
import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.analytics.daily import Calendar, Close, DailyLine, Span, daily_values
from app.analytics.marking import MAX_FALL, Quote, mark

A, B = uuid.UUID(int=1), uuid.UUID(int=2)
DAY = date(2026, 12, 1)  # a Tuesday
NO_HOLIDAYS = Calendar(frozenset(), 5)


def on(n: int) -> date:
    return DAY + timedelta(days=n)


def line(entered: int, key: uuid.UUID = A, quantity: int = 10, **more: object) -> DailyLine:
    values: dict[str, object] = {
        "invested": Decimal(500),
        "advised": True,
        "priceable": True,
        **more,
    }
    return DailyLine(key, "INR", Decimal(quantity), Decimal(entered), **values)  # type: ignore[arg-type]


def test_a_price_counts_from_its_day_until_the_next_snapshot() -> None:
    spans = [Span(on(0), on(3), [line(1000)]), Span(on(4), on(5), [line(3000, quantity=20)])]
    closes = {
        A: [
            Close(on(0), Decimal(100), A),
            Close(on(2), Decimal(110), A),
            Close(on(5), Decimal(160), A),
        ]
    }
    got = daily_values(spans, closes, on(0), NO_HOLIDAYS)
    assert [(v.day, v.value) for v in got] == [
        (on(0), Decimal(1000)), (on(1), Decimal(1000)), (on(2), Decimal(1100)),
        (on(3), Decimal(1100)), (on(4), Decimal(3000)), (on(5), Decimal(3200)),
    ]  # fmt: skip
    assert [v.priced for v in got][3:] == [Decimal(1100), Decimal(0), Decimal(3200)]
    # Starting later gives the same rows from there.
    assert daily_values(spans, closes, on(3), NO_HOLIDAYS) == got[3:]


def test_advised_amounts_leave_out_the_other_lines() -> None:
    lines = [line(1000), line(400, B, advised=False, invested=None)]
    (got,) = daily_values([Span(DAY, DAY, lines)], {}, DAY, NO_HOLIDAYS)
    assert (got.value, got.invested) == (Decimal(1400), None)  # one cost is not known
    assert (got.advised_value, got.advised_invested) == (Decimal(1000), Decimal(500))


def test_a_fall_keeps_the_entered_value_for_the_rest_of_the_snapshot() -> None:
    spans = [Span(on(0), on(4), [line(1000)])]
    closes = [
        Close(on(1), Decimal(100), A),
        Close(on(2), Decimal(50), A, on(1)),
        Close(on(3), Decimal(52), A),
    ]
    got = daily_values(spans, {A: closes}, on(0), NO_HOLIDAYS)
    assert [v.value for v in got] == [Decimal(1000)] * 5
    assert [v.priced for v in got] == [
        Decimal(0),
        Decimal(1000),
        Decimal(0),
        Decimal(0),
        Decimal(0),
    ]
    # A fall from a price before the holdings is no fall for them.
    old = [Close(on(1), Decimal(100), A, on(-9)), Close(on(2), Decimal(101), A)]
    assert daily_values(spans, {A: old}, on(0), NO_HOLIDAYS)[2].value == Decimal(1010)
    # From a merged instrument to its successor.
    moved = [Close(on(1), Decimal(100), A), Close(on(2), Decimal(50), B)]
    assert daily_values(spans, {A: moved}, on(0), NO_HOLIDAYS)[2].value == Decimal(1000)


def test_every_day_equals_the_rule_a_page_uses() -> None:
    rng = random.Random(4)  # noqa: S311 - the same made-up prices every time
    calendar = Calendar(frozenset({on(3), on(10)}), 2)
    for _ in range(200):
        held = line(rng.choice([800, 1000, 1400]))
        closes: list[Close] = []
        for n in range(20):
            if rng.random() < 0.4:
                value = Decimal(rng.choice([70, 85, 100, 110]))
                fell = closes and value < closes[-1].value * (1 - MAX_FALL)
                closes.append(Close(on(n), value, A, closes[-1].day if fell else None))
        for row in daily_values([Span(on(0), on(25), [held])], {A: closes}, on(0), calendar):
            seen = [c for c in closes if c.day <= row.day]
            page = mark(
                held.entered, held.quantity, "INR", on(0), row.day,
                Quote(seen[-1].day, seen[-1].value) if seen else None,
                holidays=calendar.holidays, stale_after=2,
                first=seen[0].value if seen else None, fell=any(c.fell_from for c in seen),
            )  # fmt: skip
            assert (row.value, row.priced > 0, row.stale) == (page.value, page.priced, page.stale)
