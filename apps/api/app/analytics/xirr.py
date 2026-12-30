"""Estimated XIRR, the money-weighted return (PLAN.md §12.2, §12.3). Money paid in is negative,
money taken out and the value at the end are positive."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal

import pyxirr

logger = logging.getLogger("intelbook.xirr")

YEAR = 365
LIMIT = 1000.0  # 100,000% a year: not a figure to show


def estimated_xirr(cash: Mapping[date, Decimal]) -> Decimal | None:
    """The return of the money over the days from the first key to the last, which may hold
    nothing: per year when they are more than a year, otherwise for those days only, as the
    other returns are shown. None when there is no answer."""
    if not cash:
        return None
    first = min(cash)
    span = (max(cash) - first).days
    days = sorted(d for d, amount in cash.items() if amount)
    if len(days) < 2 or span <= 0:
        return None
    # A year or less is solved as if it were a year long, so that the rate found is the rate of
    # those days; a rate per year of a few days would be out of all proportion.
    stretch = max(1.0, YEAR / span)
    moved = [first + timedelta(days=round((d - first).days * stretch)) for d in days]
    try:
        rate = pyxirr.xirr(moved, [float(cash[d]) for d in days])
    except pyxirr.InvalidPaymentsError:
        rate = None  # everything in one direction
    if rate is None or not -1 < rate < LIMIT:
        logger.info("XIRR has no answer", extra={"flows": len(days)})
        return None
    return Decimal(str(rate))
