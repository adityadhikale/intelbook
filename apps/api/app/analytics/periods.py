"""The dates of each return period (PLAN.md §12.2, §12.3).

A period is given by two valuation dates: the close it starts from and the close it ends on.
MTD on 26 December starts from the close of 30 November, so a flow on 1 December is inside it.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

DAY = timedelta(days=1)
# Months back for the periods that count from the as-of date.
ROLLING = {"1M": 1, "3M": 3, "6M": 6, "1Y": 12, "3Y": 36, "5Y": 60}
TO_DATE = ("MTD", "QTD", "FYTD", "YTD")


@dataclass(frozen=True)
class Period:
    code: str
    start: date  # the close the period starts from
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days


def fy_start(day: date) -> date:
    """The 1 April on or before the day."""
    return date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def months_before(day: date, months: int) -> date:
    """The same day of an earlier month, or that month's last day when it is shorter. From a
    month end to a month end: one month back from 30 June is 31 May."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    last = calendar.monthrange(year, month + 1)[1]
    month_end = day.day == calendar.monthrange(day.year, day.month)[1]
    return date(year, month + 1, last if month_end else min(day.day, last))


def period(code: str, as_of: date) -> Period:
    """One of TO_DATE or ROLLING, ending on the as-of date."""
    if code in ROLLING:
        return Period(code, months_before(as_of, ROLLING[code]), as_of)
    first = {
        "MTD": as_of.replace(day=1),
        # Calendar and Indian financial-year quarters begin in the same months.
        "QTD": as_of.replace(month=(as_of.month - 1) // 3 * 3 + 1, day=1),
        "FYTD": fy_start(as_of),
        "YTD": as_of.replace(month=1, day=1),
    }[code]
    return Period(code, first - DAY, as_of)


def financial_year(start_year: int) -> Period:
    """FY2025-26 for 2025: 1 April 2025 to 31 March 2026."""
    code = f"FY{start_year}-{(start_year + 1) % 100:02d}"
    return Period(code, date(start_year, 3, 31), date(start_year + 1, 3, 31))


def financial_quarter(start_year: int, quarter: int) -> Period:
    """Q1 is April to June; Q4 is January to March of the next calendar year."""
    if quarter not in (1, 2, 3, 4):
        raise ValueError("A quarter is 1 to 4")
    ends = [
        date(start_year, 3, 31), date(start_year, 6, 30), date(start_year, 9, 30),
        date(start_year, 12, 31), date(start_year + 1, 3, 31),
    ]  # fmt: skip
    code = f"{financial_year(start_year).code}-Q{quarter}"
    return Period(code, ends[quarter - 1], ends[quarter])


def calendar_year(year: int) -> Period:
    return Period(f"CY{year}", date(year - 1, 12, 31), date(year, 12, 31))
