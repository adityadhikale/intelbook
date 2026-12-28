"""The market price of what is held (PLAN.md §12.1): which instruments have one, and the value of
a holding line on a day. Read only: loading is in services/marketdata."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cached_property

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.marking import MAX_FALL, Marked, Quote, mark
from app.models.instrument import Instrument
from app.models.market import MarketHoliday
from app.services import app_settings

# Asset classes with a published price (§13); all others keep the entered value.
PRICED_CLASSES = ("equity", "etf", "reit", "invit", "mutual_fund")
# A sheet without quantities: its lines are stored with a quantity of 1, which has no meaning.
NO_QUANTITY_SHEET = "Cash & Others"
MAX_CHAIN = 20  # merges of merges

Held = tuple[uuid.UUID, date]  # an instrument as a holding line names it, and the snapshot date


def survivor(key: uuid.UUID, merged: dict[uuid.UUID, uuid.UUID]) -> uuid.UUID:
    """The instrument that a merged one became; any other is itself."""
    for _ in range(MAX_CHAIN):
        if key not in merged:
            break
        key = merged[key]
    return key


async def merges(db: AsyncSession) -> dict[uuid.UUID, uuid.UUID]:
    pairs = await db.execute(
        select(Instrument.id, Instrument.merged_into_id).where(
            Instrument.merged_into_id.is_not(None)
        )
    )
    return {key: into for key, into in pairs.tuples() if into}


@dataclass(frozen=True)
class Track:
    """The prices of one instrument from a snapshot day up to the day of the valuation."""

    first: Decimal
    latest: Quote
    fell: bool  # more than MAX_FALL from one price to the next


# One price a day: NSE before BSE before the others (§13), and an instrument's own before one that
# was loaded for an instrument merged into it. AMFI also lists exchange-traded funds, but its value
# is not their market price: mixing the two would look like a rise or a fall.
TRACKS = text("""
WITH held AS (
    SELECT * FROM unnest(CAST(:heirs AS uuid[]), CAST(:days AS date[])) AS h(heir, since)
), ids AS (
    SELECT * FROM unnest(CAST(:ids AS uuid[]), CAST(:owners AS uuid[])) AS i(id, heir)
), daily AS (
    SELECT DISTINCT ON (h.heir, h.since, p.price_date) h.heir, h.since, p.price_date, p.close
    FROM held h
    JOIN ib_instruments n ON n.id = h.heir AND n.currency = 'INR'
        AND n.asset_class = ANY(CAST(:classes AS text[]))
    JOIN ids i ON i.heir = h.heir
    JOIN ib_prices p ON p.instrument_id = i.id
        AND (p.source <> 'amfi' OR n.asset_class = 'mutual_fund')
        AND p.price_date >= h.since AND p.price_date <= CAST(:day AS date)
    ORDER BY h.heir, h.since, p.price_date,
        array_position(ARRAY['nse', 'bse', 'amfi', 'vendor'], p.source), (p.instrument_id <> h.heir)
), steps AS (
    SELECT *, lag(close) OVER (PARTITION BY heir, since ORDER BY price_date) AS before FROM daily
)
SELECT heir, since, (array_agg(close ORDER BY price_date))[1],
    (array_agg(close ORDER BY price_date DESC))[1], max(price_date),
    coalesce(bool_or(close < before * CAST(:floor AS numeric)), false)
FROM steps GROUP BY heir, since
""")


@dataclass(frozen=True)
class Prices:
    """Prices for a set of held instruments on one day."""

    day: date
    tracks: dict[Held, Track]
    holidays: frozenset[date] = frozenset()
    stale_after: int = 5

    @cached_property
    def instruments(self) -> list[uuid.UUID]:
        return sorted({key for key, _ in self.tracks})

    def mark(
        self, held: Held, sheet: str | None, currency: str, quantity: Decimal, entered: Decimal
    ) -> Marked:
        track = self.tracks.get(held)
        if track is None or currency != "INR" or sheet == NO_QUANTITY_SHEET:
            return Marked(entered, False)
        return mark(
            entered, quantity, currency, held[1], self.day, track.latest,
            holidays=self.holidays, stale_after=self.stale_after,
            first=track.first, fell=track.fell,
        )  # fmt: skip


async def prices_for(db: AsyncSession, held: Iterable[Held], day: date) -> Prices:
    wanted = set(held)
    if not wanted:
        return Prices(day, {})
    merged = await merges(db)
    heir_of = {key: survivor(key, merged) for key, _ in wanted}
    heirs = set(heir_of.values())
    owners = {key: key for key in heirs}
    owners |= {key: heir for key in merged if (heir := survivor(key, merged)) in heirs}
    pairs = sorted({(heir_of[key], since) for key, since in wanted})
    rows = await db.execute(
        TRACKS,
        {
            "heirs": [h for h, _ in pairs], "days": [d for _, d in pairs],
            "ids": list(owners), "owners": list(owners.values()),
            "classes": list(PRICED_CLASSES), "day": day, "floor": 1 - MAX_FALL,
        },
    )  # fmt: skip
    found = {
        (heir, since): Track(first, Quote(on, latest), fell)
        for heir, since, first, latest, on, fell in rows.tuples()
    }
    tracks = {
        (key, since): track for key, since in wanted if (track := found.get((heir_of[key], since)))
    }
    if not tracks:
        return Prices(day, {})
    holidays = await db.execute(
        select(MarketHoliday.holiday_date).where(MarketHoliday.holiday_date <= day)
    )
    limit = await app_settings.whole_number(db, "stale_price_days")
    return Prices(day, tracks, frozenset(holidays.scalars()), limit)
