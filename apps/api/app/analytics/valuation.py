"""Valuation of a client's holdings (PLAN.md §12.1, §12.2).

The value of a line is its marked value where there is a market price, else the value the template
carried. A line is advised only when both its account and the line itself are
advised; everything else is memo. Payables are negative values and reduce totals. Percentages
are percentage points.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.analytics.marking import Marked

STALE_ACCOUNT_DAYS = 35
ZERO = Decimal(0)
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class Line:
    """One holding line of an account's snapshot, with what the groupings need."""

    account_id: uuid.UUID
    holder_id: uuid.UUID
    sleeve: str | None
    instrument_id: uuid.UUID
    instrument_name: str
    isin: str | None
    asset_class: str
    sector: str | None
    currency: str
    quantity: Decimal
    avg_cost: Decimal | None
    invested: Decimal | None
    value: Decimal
    advised: bool
    price: Marked | None = None  # how the value was found; None: as entered
    invested_native: Decimal | None = None  # the cost in the holding's own currency
    fx_rate: Decimal | None = None  # rupees for one unit of it, as `invested` was worked out
    fund_house: str | None = None


@dataclass(frozen=True)
class Totals:
    value: Decimal
    invested: Decimal  # cost of the lines that carry a cost
    pnl: Decimal  # value minus cost, over the same lines
    lines: int
    lines_without_cost: int

    @property
    def return_on_cost(self) -> Decimal | None:
        """Percentage points over the lines that carry a cost; None with no cost to compare."""
        return None if self.invested <= 0 else self.pnl / self.invested * HUNDRED


def totals(lines: Iterable[Line]) -> Totals:
    value = invested = pnl = ZERO
    count = missing = 0
    for line in lines:
        count += 1
        value += line.value
        if line.invested is None:
            missing += 1
            continue
        invested += line.invested
        pnl += line.value - line.invested
    return Totals(value, invested, pnl, count, missing)


def combine(parts: Iterable[Totals]) -> Totals:
    """The totals of several groups of lines taken together."""
    value = invested = pnl = ZERO
    count = missing = 0
    for t in parts:
        value += t.value
        invested += t.invested
        pnl += t.pnl
        count += t.lines
        missing += t.lines_without_cost
    return Totals(value, invested, pnl, count, missing)


@dataclass(frozen=True)
class Group:
    """The lines of one account, asset class and advised flag, already added up."""

    account_id: uuid.UUID
    holder_id: uuid.UUID
    sleeve: str | None
    asset_class: str
    advised: bool
    totals: Totals


@dataclass(frozen=True)
class Pricing:
    """How many lines are at a market price, and which need a look."""

    lines: int = 0
    priced: int = 0
    stale: int = 0
    to_check: int = 0
    latest: date | None = None  # the newest price used


def pricing(lines: int, marks: Iterable[Marked | None]) -> Pricing:
    found = [m for m in marks if m is not None]
    used = [m for m in found if m.priced]
    return Pricing(
        lines,
        len(used),
        sum(m.stale for m in used),
        sum(m.check for m in found),
        max((m.price_date for m in used if m.price_date), default=None),
    )


def split(lines: Iterable[Line]) -> tuple[list[Line], list[Line]]:
    """(advised, memo)."""
    advised: list[Line] = []
    memo: list[Line] = []
    for line in lines:
        (advised if line.advised else memo).append(line)
    return advised, memo


def group_by[T, K](lines: Iterable[T], key: Callable[[T], K]) -> dict[K, list[T]]:
    out: dict[K, list[T]] = {}
    for line in lines:
        out.setdefault(key(line), []).append(line)
    return out


def age_days(as_of: date, today: date) -> int:
    return (today - as_of).days


def is_stale(as_of: date, today: date, limit: int = STALE_ACCOUNT_DAYS) -> bool:
    return age_days(as_of, today) > limit
