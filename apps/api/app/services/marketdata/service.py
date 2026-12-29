"""Loads market-data files and keeps the record of each run (PLAN.md M12, §13).

load_file() is the one way in, for a downloaded file and for one an Admin loads on the server.
All rows of a file are saved together or not at all; loading a day again replaces its figures.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.marking import trading_days_after
from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.models.job import Job
from app.models.market import (
    RUN_SOURCES,
    Benchmark,
    BenchmarkValue,
    FxRate,
    MarketDataRun,
    MarketHoliday,
    Price,
)
from app.models.user import User
from app.services import app_settings, jobs, totals
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext
from app.services.daily_values import queue_all
from app.services.marketdata import readers
from app.services.marketdata.download import URLS, fetch
from app.services.marketdata.readers import MarketFileError, PriceRow
from app.services.notices import MARKET_DATA_FAILED, queue_admin_notice
from app.services.portfolio import today_ist
from app.services.prices import PRICED_CLASSES, mark_falls, merges, survivor

logger = logging.getLogger("intelbook.marketdata")

Factory = async_sessionmaker[AsyncSession]
DOWNLOADS = tuple(URLS)
# Files of one trading day. AMFI's file holds the latest NAV of every scheme, each with its date.
DAILY = ("nse", "bse")
BATCH = 1000
RUNS_SHOWN = 100
DOWNLOADS_OFF = "Automatic downloads are switched off."
CUT_OFF = "The load was cut off before it finished."
CUT_OFF_AFTER = timedelta(hours=1)
QUIET_FOR = timedelta(hours=3)
FAILED = "The file could not be loaded. The IntelBook team can see the reason in the log."
CODE_COLUMN = {"nse": "nse_symbol", "bse": "bse_code", "amfi": "amfi_code"}


# --- loading ----------------------------------------------------------------------------------


async def _upsert(db: AsyncSession, model: Any, rows: list[dict[str, Any]]) -> int:
    table = model.__table__
    keys = [c.name for c in table.primary_key]
    for start in range(0, len(rows), BATCH):
        part = rows[start : start + BATCH]
        query = insert(table).values(part)
        changed = {name: query.excluded[name] for name in part[0] if name not in keys}
        await db.execute(query.on_conflict_do_update(index_elements=keys, set_=changed))
    return len(rows)


@dataclass(frozen=True)
class Known:
    """What finding the price of an instrument needs."""

    id: uuid.UUID
    isin: str | None
    code: str | None
    asset_class: str
    currency: str
    merged_into: uuid.UUID | None


def match_prices(
    known: list[Known], found: list[PriceRow]
) -> dict[tuple[uuid.UUID, date], Decimal]:
    """Each price with the instrument it belongs to: by ISIN, and by the publisher's own code
    only for an instrument without one. An instrument that took over a merged one and has no ISIN
    is found by the ISIN of the merged one. Its own code is then not
    trusted, because the file may give it another ISIN. Anything ambiguous gets no price."""
    merged = {k.id: k.merged_into for k in known if k.merged_into}
    live = {
        k.id: k
        for k in known
        if not k.merged_into and k.currency == "INR" and k.asset_class in PRICED_CLASSES
    }
    inherited: dict[uuid.UUID, set[str]] = {}
    for k in known:
        heir = live.get(survivor(k.id, merged)) if k.merged_into else None
        if k.isin and heir and not heir.isin:
            inherited.setdefault(heir.id, set()).add(k.isin)
    by_isin = {k.isin: [k.id] for k in live.values() if k.isin}
    for key, isins in inherited.items():
        if len(isins) == 1:
            by_isin.setdefault(next(iter(isins)), []).append(key)
    by_code: dict[str, list[uuid.UUID]] = {}
    for k in live.values():
        if k.code and not k.isin and k.id not in inherited:
            by_code.setdefault(k.code.upper(), []).append(k.id)
    # A code that stands for two securities on one day identifies neither.
    uses = Counter((row.code.upper(), row.day) for row in found)
    out: dict[tuple[uuid.UUID, date], Decimal] = {}
    for row in found:
        ids = {key for isin in row.isins for key in by_isin.get(isin, [])}
        code = row.code.upper()
        if not ids and uses[code, row.day] == 1:
            ids = set(by_code.get(code, []))
        for key in ids:
            out[key, row.day] = row.close
    return out


async def _load_prices(
    db: AsyncSession, source: str, found: list[PriceRow]
) -> tuple[int, date | None]:
    known = await db.execute(
        select(
            Instrument.id, Instrument.isin, getattr(Instrument, CODE_COLUMN[source]),
            Instrument.asset_class, Instrument.currency, Instrument.merged_into_id,
        ).where(Instrument.is_deleted.is_(False))
    )  # fmt: skip
    prices = match_prices([Known(*row) for row in known.tuples()], found)
    stored = await db.execute(
        select(Price.instrument_id, Price.price_date, Price.close).where(
            Price.source == source, Price.price_date.in_({day for _, day in prices})
        )
    )
    before = {(key, day): close for key, day, close in stored.tuples()}
    # AMFI repeats the old value of a closed scheme every day: that changes nothing.
    # Compared as the column keeps it, with 8 decimals.
    changed = sorted(key for key, close in prices.items() if before.get(key) != round(close, 8))
    now = datetime.now(UTC)
    rows = [
        {"instrument_id": key, "price_date": day, "source": source, "close": close,
         "loaded_at": now}
        for (key, day), close in sorted(prices.items())
    ]  # fmt: skip
    count = await _upsert(db, Price, rows)
    if not changed:
        return count, None
    await mark_falls(db, source, changed)
    return count, min(day for _, day in changed)


async def _load(
    db: AsyncSession, source: str, day: date | None, data: bytes
) -> tuple[int, date | None]:
    """(rows stored, the first day whose account values change, if any do)."""
    text = readers.file_text(data)
    if source in CODE_COLUMN:
        read = readers.read_amfi if source == "amfi" else readers.read_bhavcopy
        prices = await asyncio.to_thread(read, text, *(() if source == "amfi" else (source,)))
        if not prices:
            raise MarketFileError("The file holds no prices.")
        _check_days({p.day for p in prices}, day if source in DAILY else None)
        return await _load_prices(db, source, prices)
    if source == "fbil":
        rates = readers.read_rates(text)
        _not_empty(rates)
        _check_days({r.day for r in rates}, None)
        count = await _upsert(
            db, FxRate,
            [{"rate_date": r.day, "base": r.name, "quote": "INR", "source": "fbil",
              "rate": r.value} for r in rates],
        )  # fmt: skip
        return count, None
    if source == "holidays":
        holidays = readers.read_holidays(text)
        _not_empty(holidays)
        count = await _upsert(
            db, MarketHoliday,
            [{"holiday_date": h.day, "exchange": "NSE", "description": h.description or None}
             for h in holidays],
        )  # fmt: skip
        return count, min(h.day for h in holidays)  # which prices are old
    values = readers.read_benchmark_values(text)
    _not_empty(values)
    _check_days({v.day for v in values}, None)
    named = await db.execute(
        select(func.lower(Benchmark.name), Benchmark.id).where(Benchmark.is_deleted.is_(False))
    )
    ids = {name: key for name, key in named.tuples()}
    unknown = sorted({v.name[:40] for v in values if v.name.lower() not in ids})
    if unknown:
        raise MarketFileError(f"Not a benchmark in IntelBook: {', '.join(unknown[:3])}.")
    rows = {
        (ids[v.name.lower()], v.day): {
            "benchmark_id": ids[v.name.lower()], "value_date": v.day, "value": v.value,
        }
        for v in values
    }  # fmt: skip
    return await _upsert(db, BenchmarkValue, list(rows.values())), None


def _not_empty(rows: list[Any]) -> None:
    if not rows:
        raise MarketFileError("The file has no rows below its header.")


def _check_days(days: Iterable[date], expected: date | None) -> None:
    found = set(days)
    if expected is not None and found != {expected}:
        raise MarketFileError(f"The file is not the one of {expected}.")
    if any(d > today_ist() for d in found):
        raise MarketFileError("The file has a date in the future.")


async def _notify(db: AsyncSession, source: str, day: str, reason: str, scheduled: bool) -> None:
    """Email Admins about a failed load. The schedule can catch up on several days at once: that
    is one email per source, and the page lists every day."""
    if scheduled:
        sent = select(Job.id).where(
            Job.job_type == "send_email",
            Job.payload["notice"].astext == MARKET_DATA_FAILED,
            Job.payload["source"].astext == source,
            Job.payload["scheduled"].astext == "true",
            Job.created_at > func.now() - QUIET_FOR,
        )
        if (await db.execute(sent.limit(1))).first():
            return
    details = {"source": source, "date": day, "reason": reason, "scheduled": scheduled}
    await queue_admin_notice(db, MARKET_DATA_FAILED, details)


async def _is_loaded(db: AsyncSession, source: str, day: date) -> bool:
    found = select(MarketDataRun.id).where(
        MarketDataRun.source == source,
        MarketDataRun.for_date == day,
        MarketDataRun.status == "ok",
    )
    return (await db.execute(found.limit(1))).first() is not None


async def close_cut_off(factory: Factory) -> None:
    """A stopped server can leave a run behind that nobody finishes. The worker closes it."""
    async with factory() as db:
        await db.execute(
            update(MarketDataRun)
            .where(
                MarketDataRun.status == "running",
                MarketDataRun.started_at < func.now() - CUT_OFF_AFTER,
            )
            .values(status="failed", error=CUT_OFF, finished_at=func.now())
        )
        await db.commit()


async def load_file(
    factory: Factory, source: str, day: date | None, data: bytes | None = None,
    *, started_by: uuid.UUID | None = None, tell_admins: bool = False,
    downloads: bool = True,
) -> tuple[bool, str]:  # fmt: skip
    """Load one file, or download it when `data` is None. (worked, what happened). A bad file or
    a site that does not answer is a failed run, not an error; `tell_admins` emails them then."""
    if source not in RUN_SOURCES or (source in DAILY and day is None):
        raise ValueError("Unknown source, or a daily source without its date")
    run_id = uuid.uuid4()
    async with factory() as db:
        db.add(MarketDataRun(id=run_id, source=source, for_date=day, started_by=started_by,
                             status="running"))  # fmt: skip
        await db.commit()
    rows, error = 0, None
    try:
        if data is None:
            if not downloads:
                raise MarketFileError(DOWNLOADS_OFF)
            assert day is not None  # noqa: S101 - downloads always name a day
            data = await asyncio.to_thread(fetch, source, day)
        async with factory() as db:
            rows, first = await _load(db, source, day, data)
            if first is not None:
                await queue_all(db, first)
            if source == "benchmarks":
                await totals.queue(db)
            await db.commit()
    except MarketFileError as exc:
        error = str(exc)
    except Exception:
        logger.exception("Market data could not be loaded", extra={"source": source})
        error = FAILED
    async with factory() as db:
        run = (
            await db.execute(select(MarketDataRun).where(MarketDataRun.id == run_id))
        ).scalar_one()
        run.status = "failed" if error else "ok"
        run.rows_loaded, run.error = None if error else rows, error
        run.finished_at = func.now()
        await write_audit(
            db,
            AuditEvent(
                event_type="MARKET_DATA_RUN",
                entity_type="market_data_run",
                entity_id=run_id,
                user_id=started_by,
                after_state={"source": source, "for_date": day.isoformat() if day else None,
                             "status": run.status, "rows": run.rows_loaded, "error": error},
            ),
        )  # fmt: skip
        if error and tell_admins:
            await _notify(db, source, day.isoformat() if day else "-", error, started_by is None)
        await db.commit()
    return error is None, error or f"Rows loaded: {rows}."


async def _still_wanted(factory: Factory, payload: dict[str, Any], downloads: bool) -> bool:
    """A scheduled load can wait in the queue: look again whether it is needed."""
    source, day = payload["source"], date.fromisoformat(payload["date"])
    if source not in DAILY:
        # AMFI only has the newest file, and a later time has been queued for that.
        if day < today_ist() - timedelta(days=1):
            return False
    else:
        async with factory() as db:
            if await _is_loaded(db, source, day):
                return False
    if not downloads and payload.get("key"):
        # Switched off since. Without its key the time counts as not tried, so the schedule
        # comes back to it when downloads are on again.
        async with factory() as db:
            await db.execute(
                update(Job)
                .where(
                    Job.job_type == "load_market_data", Job.payload["key"].astext == payload["key"]
                )
                .values(payload=Job.payload.op("-")(literal_column("'key'::text")))
            )
            await db.commit()
    return downloads


async def tell_lost(factory: Factory) -> int:
    """Email Admins about a load whose job itself failed, such as a worker that stopped during
    every attempt: it could not send its own notice. Once per job."""
    async with factory() as db:
        lost = (
            await db.execute(
                select(Job)
                .where(
                    Job.job_type == "load_market_data",
                    Job.status == "failed",
                    Job.payload["told"].astext.is_(None),
                    Job.payload["by"].astext.is_not(None) | (Job.payload["tell"].astext == "true"),
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
        told = 0
        for job in list(lost):
            source, day, by = job.payload["source"], job.payload["date"], job.payload.get("by")
            job.payload = {**job.payload, "told": True}
            if source in DAILY and await _is_loaded(db, source, date.fromisoformat(day)):
                continue  # loaded in another way since
            await _notify(db, source, day, CUT_OFF, scheduled=not by)
            told += 1
        await db.commit()
        return told


async def run_job(factory: Factory, payload: dict[str, Any], downloads: bool) -> None:
    """The `load_market_data` job: one source for one day. A failure is emailed when an Admin
    asked for the load, or when the schedule says so (`tell`)."""
    if not payload.get("by") and not await _still_wanted(factory, payload, downloads):
        return
    by = payload.get("by")
    await load_file(
        factory, payload["source"], date.fromisoformat(payload["date"]),
        started_by=uuid.UUID(by) if by else None, tell_admins=bool(by or payload.get("tell")),
        downloads=downloads,
    )  # fmt: skip


async def request_run(
    db: AsyncSession, auth: AuthContext, source: str, day: date, downloads: bool
) -> None:
    """An Admin asks for a source to be loaded again for a date."""
    if not downloads:
        raise AppError(409, DOWNLOADS_OFF, [{"code": "DOWNLOADS_OFF"}])
    today = today_ist()
    if day > today:
        raise AppError(422, "Choose a date that is not in the future.",
                       [{"code": "INVALID", "field": "date"}])  # fmt: skip
    if source == "amfi" and day != today:
        raise AppError(
            422, "AMFI only offers today's file.", [{"code": "INVALID", "field": "date"}]
        )
    await jobs.enqueue(
        db, "load_market_data",
        {"source": source, "date": day.isoformat(), "by": str(auth.user.id)},
    )  # fmt: skip


# --- status -----------------------------------------------------------------------------------


async def recent_runs(db: AsyncSession) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(MarketDataRun, User.full_name)
        .outerjoin(User, User.id == MarketDataRun.started_by)
        .order_by(MarketDataRun.started_at.desc(), MarketDataRun.id)
        .limit(RUNS_SHOWN)
    )
    return [
        {
            "id": str(run.id), "source": run.source, "for_date": run.for_date,
            "started_at": run.started_at, "finished_at": run.finished_at, "status": run.status,
            "rows_loaded": run.rows_loaded, "error": run.error, "started_by_name": name,
        }
        for run, name in rows.tuples()
    ]  # fmt: skip


async def latest_by_source(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """The last run and the last successful run of every source."""
    query = (
        select(MarketDataRun)
        .distinct(MarketDataRun.source)
        .order_by(MarketDataRun.source, MarketDataRun.started_at.desc())
    )
    last = {r.source: r for r in (await db.execute(query)).scalars()}
    good = {
        r.source: r for r in (await db.execute(query.where(MarketDataRun.status == "ok"))).scalars()
    }
    return {
        source: {
            "source": source,
            "last_status": last[source].status if source in last else None,
            "last_run_at": last[source].started_at if source in last else None,
            "last_ok_at": good[source].started_at if source in good else None,
            "last_ok_date": good[source].for_date if source in good else None,
        }
        for source in RUN_SOURCES
    }


async def stale_instruments(db: AsyncSession) -> list[dict[str, Any]]:
    """Held instruments that have a published price but no recent one here (§12.1)."""
    limit = await app_settings.whole_number(db, "stale_price_days")
    today = today_ist()
    latest = (
        select(Snapshot.id)
        .join(Account, Account.id == Snapshot.account_id)
        .join(Client, Client.id == Account.client_id)
        .where(
            Snapshot.status == "current",
            Snapshot.is_deleted.is_(False),
            Snapshot.as_of_date <= today,
            Account.is_deleted.is_(False),
            Client.is_deleted.is_(False),
            Account.closed_on.is_(None) | (Account.closed_on > today),
        )
        .distinct(Snapshot.account_id)
        .order_by(Snapshot.account_id, Snapshot.as_of_date.desc())
        .subquery()
    )
    lines = (
        select(HoldingLine.instrument_id)
        .where(
            HoldingLine.snapshot_id.in_(select(latest.c.id)),
            HoldingLine.is_deleted.is_(False),
            HoldingLine.quantity != 0,
        )
        .distinct()
    )
    merged = await merges(db)
    # Lines keep the instrument they were entered with, also after a merge.
    held = {survivor(key, merged) for key in (await db.execute(lines)).scalars()}
    newest = (
        select(Price.instrument_id, func.max(Price.price_date).label("day"))
        .join(Instrument, Instrument.id == Price.instrument_id)
        # The same prices as in valuations (services/prices.py): AMFI for mutual funds only.
        .where(
            Price.instrument_id.in_(held),
            (Price.source != "amfi") | (Instrument.asset_class == "mutual_fund"),
        )
        .group_by(Price.instrument_id)
        .subquery()
    )
    rows = await db.execute(
        select(
            Instrument.id, Instrument.name, Instrument.isin, Instrument.asset_class, newest.c.day
        )
        .outerjoin(newest, newest.c.instrument_id == Instrument.id)
        .where(
            Instrument.id.in_(held),
            Instrument.asset_class.in_(PRICED_CLASSES),
            Instrument.currency == "INR",
        )
        .order_by(newest.c.day.asc().nulls_first(), Instrument.name, Instrument.id)
    )
    holidays = set(
        (
            await db.execute(
                select(MarketHoliday.holiday_date).where(
                    MarketHoliday.holiday_date > today - timedelta(days=60)
                )
            )
        ).scalars()
    )

    def old(day: date | None) -> bool:
        return (
            day is None
            or day < today - timedelta(days=60)
            or trading_days_after(day, today, holidays) > limit
        )

    return [
        {"instrument_id": str(key), "name": name, "isin": isin, "asset_class": kind,
         "last_price_date": day}
        for key, name, isin, kind, day in rows.tuples()
        if old(day)
    ]  # fmt: skip


async def status(db: AsyncSession, downloads: bool) -> dict[str, Any]:
    return {
        "downloads_on": downloads,
        "sources": list((await latest_by_source(db)).values()),
        "runs": await recent_runs(db),
        "stale": await stale_instruments(db),
    }
