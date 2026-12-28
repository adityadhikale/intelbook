"""When the daily price files are due (PLAN.md M12, §13)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.services.clients import IST
from app.services.marketdata.schedule import Load, due

MON, TUE, FRI = date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 25)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST).astimezone(UTC)


def nse(now: datetime, day: date) -> Load | None:
    return next((x for x in due(now) if (x.source, x.day) == ("nse", day)), None)


@pytest.mark.parametrize(
    ("now", "attempt", "last"),
    [
        (at(MON, 19, 29), None, False),
        (at(MON, 19, 30), 1, False),
        (at(MON, 21, 30), 2, False),
        (at(TUE, 6, 59), 2, False),
        (at(TUE, 7), 3, True),
        (at(TUE, 19, 30), 3, True),
    ],
)
def test_times_of_a_trading_day(now: datetime, attempt: int | None, last: bool) -> None:
    found = nse(now, MON)
    assert found == (Load("nse", MON, attempt, last) if attempt else None)


def test_only_trading_days_and_the_last_week() -> None:
    now = at(MON, 20)
    days = {x.day for x in due(now, {FRI}) if x.source == "bse"}
    week = {MON - timedelta(days=n) for n in range(8)}
    assert days == {d for d in week if d.weekday() < 5} - {FRI}
    assert {x.last for x in due(now) if x.source == "nse" and x.day != MON} == {True}


def test_amfi_only_offers_its_newest_file() -> None:
    def navs(now: datetime) -> list[Load]:
        return [x for x in due(now) if x.source == "amfi"]

    sunday = MON - timedelta(days=1)
    assert navs(at(MON, 22)) == [Load("amfi", sunday, 2, True)]
    assert navs(at(MON, 23)) == [Load("amfi", MON, 1, False)]
    assert navs(at(TUE, 7)) == [Load("amfi", MON, 2, True)]
