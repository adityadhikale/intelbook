"""Marked value of one holding line (PLAN.md §12.1): quantity x price x rupees per unit."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

STALE_PRICE_DAYS = 5  # trading days


@dataclass(frozen=True)
class Quote:
    day: date
    value: Decimal


@dataclass(frozen=True)
class Marked:
    value: Decimal  # in rupees
    priced: bool  # False: the entered value
    price_date: date | None = None
    stale: bool = False  # the price or the rate
    rate_date: date | None = None


def trading_days_after(day: date, until: date, holidays: Collection[date] = ()) -> int:
    """Weekdays that are not holidays, after `day` and up to `until`."""
    count = 0
    while day < until:
        day += timedelta(days=1)
        count += day.weekday() < 5 and day not in holidays
    return count


def mark(
    entered: Decimal,
    quantity: Decimal,
    currency: str,
    snapshot_date: date,
    on: date,
    price: Quote | None,
    rate: Quote | None = None,
    holidays: Collection[date] = (),
    stale_after: int = STALE_PRICE_DAYS,
) -> Marked:
    """`price` and `rate` (rupees per unit of the currency) are the latest on or before `on`.
    A price from before the snapshot is older than the entered value, so that value stays; the
    same without a price, or when a foreign currency has no rate from the snapshot day on."""
    for quote in (price, rate):
        if quote is not None and quote.day > on:
            raise ValueError("A price or rate is from after the valuation day")
    if price is None or price.day < snapshot_date:
        return Marked(entered, False)

    def old(quote: Quote) -> bool:
        return trading_days_after(quote.day, on, holidays) > stale_after

    if currency == "INR":
        return Marked(quantity * price.value, True, price.day, old(price))
    if rate is None or rate.day < snapshot_date:
        return Marked(entered, False)
    value = quantity * price.value * rate.value
    return Marked(value, True, price.day, old(price) or old(rate), rate.day)
