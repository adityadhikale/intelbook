"""When the daily price files are loaded (PLAN.md M12, §13). All times are IST.

- NSE and BSE: 19:30 on trading days, again at 21:30 and at 07:00 the next day while the day has
  not been loaded.
- AMFI: 23:00 every day, and always again at 07:00: some fund houses publish late.

queue_due() is called by the worker about once a minute and queues each time once. A worker that
was off catches up: the last time of each missed trading day for NSE and BSE, and the latest one
for AMFI, whose file only holds the newest NAVs. Admins are emailed when the last time of a day
fails, not before; when several days are caught up at once, once per source.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.job import Job
from app.models.market import MarketDataRun, MarketHoliday
from app.services import jobs
from app.services.clients import IST

LOCK = 0x69626D61726B6574  # "ibmarket": two workers never queue the same time twice
LOOK_BACK = timedelta(days=7)
EXCHANGES = ("nse", "bse")
# (days after the day of the prices, time)
EXCHANGE_TIMES = ((0, time(19, 30)), (0, time(21, 30)), (1, time(7)))
AMFI_TIMES = ((0, time(23)), (1, time(7)))


@dataclass(frozen=True)
class Load:
    source: str
    day: date
    attempt: int  # 1 for the first time of that day
    last: bool

    @property
    def key(self) -> str:
        return f"{self.source}:{self.day.isoformat()}:{self.attempt}"


def _latest(
    source: str, day: date, times: tuple[tuple[int, time], ...], now: datetime
) -> Load | None:
    """The newest of the day's times that has passed."""
    passed = [
        n
        for n, (after, at) in enumerate(times, 1)
        if datetime.combine(day + timedelta(days=after), at, IST) <= now
    ]
    return Load(source, day, passed[-1], passed[-1] == len(times)) if passed else None


def due(now: datetime, holidays: Collection[date] = ()) -> list[Load]:
    """What should have been tried by `now`, oldest day first."""
    today = now.astimezone(IST).date()
    days = [today - timedelta(days=n) for n in range(LOOK_BACK.days, -1, -1)]
    out = [
        load
        for day in days
        if day.weekday() < 5 and day not in holidays
        for source in EXCHANGES
        if (load := _latest(source, day, EXCHANGE_TIMES, now))
    ]
    navs = [load for day in days if (load := _latest("amfi", day, AMFI_TIMES, now))]
    return out + navs[-1:]


async def queue_due(factory: async_sessionmaker[AsyncSession]) -> int:
    """Queue what is due and neither queued before nor loaded. Returns how many jobs were added."""
    async with factory() as db:
        if not (await db.execute(select(func.pg_try_advisory_xact_lock(LOCK)))).scalar_one():
            return 0
        now = (await db.execute(select(func.now()))).scalar_one()
        since = now.astimezone(IST).date() - LOOK_BACK
        holidays = set(
            (
                await db.execute(
                    select(MarketHoliday.holiday_date).where(MarketHoliday.holiday_date >= since)
                )
            ).scalars()
        )
        loads = due(now, holidays)
        key = Job.payload["key"].astext
        queued = set(
            (
                await db.execute(
                    select(key).where(
                        Job.job_type == "load_market_data", key.in_([x.key for x in loads])
                    )
                )
            ).scalars()
        )
        loaded = {
            (source, day)
            for source, day in (
                await db.execute(
                    select(MarketDataRun.source, MarketDataRun.for_date).where(
                        MarketDataRun.source.in_(EXCHANGES),
                        MarketDataRun.status == "ok",
                        MarketDataRun.for_date >= since,
                    )
                )
            ).tuples()
        }
        missing = [x for x in loads if x.key not in queued and (x.source, x.day) not in loaded]
        for x in missing:
            payload = {"source": x.source, "date": x.day.isoformat(), "key": x.key,
                       "tell": x.last}  # fmt: skip
            await jobs.enqueue(db, "load_market_data", payload, commit=False)
        await db.commit()
        return len(missing)
