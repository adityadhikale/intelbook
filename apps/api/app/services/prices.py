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

from app.analytics.daily import Close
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


# Which price counts when a day has several: NSE before BSE before the others (§13).
RANK = "array_position(ARRAY['nse', 'bse', 'amfi', 'vendor'], {0}.source)"
# AMFI also lists exchange-traded funds, but its value is not their market price: mixing the two
# would look like a rise or a fall.
USABLE = "({0}.source <> 'amfi' OR n.asset_class = 'mutual_fund')"
# An instrument's own price comes before one that was loaded for an instrument merged into it. A
# fall was marked when the price was loaded (`mark_falls`); it counts when both prices are from the
# snapshot day on, in any source: the file of one exchange may be missing on the day before. Only
# the step from a merged instrument to its successor is compared here.
TRACKS = text(f"""
WITH held AS (
    SELECT * FROM unnest(CAST(:heirs AS uuid[]), CAST(:days AS date[])) AS h(heir, since)
), ids AS (
    SELECT * FROM unnest(CAST(:ids AS uuid[]), CAST(:owners AS uuid[])) AS i(id, heir)
), each AS (
    SELECT h.heir, h.since, i.id, n.asset_class, a.price_date AS first_day, a.close AS first,
        z.price_date AS last_day, z.close AS last, z.rank AS last_rank, a.rank AS first_rank
    FROM held h
    JOIN ib_instruments n ON n.id = h.heir AND n.currency = 'INR'
        AND n.asset_class = ANY(CAST(:classes AS text[]))
    JOIN ids i ON i.heir = h.heir
    CROSS JOIN LATERAL (
        SELECT p.price_date, p.close, {RANK.format("p")} AS rank FROM ib_prices p
        WHERE p.instrument_id = i.id AND p.price_date >= h.since
            AND p.price_date <= CAST(:day AS date) AND {USABLE.format("p")}
        ORDER BY p.price_date, rank LIMIT 1
    ) a
    CROSS JOIN LATERAL (
        SELECT p.price_date, p.close, {RANK.format("p")} AS rank FROM ib_prices p
        WHERE p.instrument_id = i.id AND p.price_date >= h.since
            AND p.price_date <= CAST(:day AS date) AND {USABLE.format("p")}
        ORDER BY p.price_date DESC, rank LIMIT 1
    ) z
), moved AS (
    SELECT DISTINCT e.heir, e.since
    FROM each e
    JOIN ids o ON o.heir = e.heir AND o.id <> e.id
    JOIN ib_instruments n ON n.id = e.heir
    CROSS JOIN LATERAL (
        SELECT p.close FROM ib_prices p
        WHERE p.instrument_id = o.id AND p.price_date >= e.since
            AND p.price_date < e.first_day AND {USABLE.format("p")}
        ORDER BY p.price_date DESC, {RANK.format("p")} LIMIT 1
    ) b
    WHERE e.first < b.close * CAST(:floor AS numeric)
), judged AS (
    SELECT e.*, m.heir IS NOT NULL OR EXISTS (
        SELECT 1 FROM ib_prices p JOIN ib_instruments n ON n.id = e.heir
        WHERE p.instrument_id = e.id AND p.fell_from >= e.since
            AND p.price_date <= CAST(:day AS date) AND {USABLE.format("p")}
    ) AS fell
    FROM each e LEFT JOIN moved m ON m.heir = e.heir AND m.since = e.since
)
SELECT heir, since,
    (array_agg(first ORDER BY first_day, first_rank, id <> heir))[1],
    (array_agg(last ORDER BY last_day DESC, last_rank, id <> heir))[1],
    max(last_day), bool_or(fell)
FROM judged GROUP BY heir, since
""")  # noqa: S608 - only the constants above

# Every price in a range of days, one a day.
CLOSES = text(f"""
SELECT DISTINCT ON (i.heir, p.price_date)
    i.heir, p.price_date, p.close, p.instrument_id,
    max(p.fell_from) OVER (PARTITION BY i.heir, p.price_date)
FROM unnest(CAST(:ids AS uuid[]), CAST(:owners AS uuid[])) AS i(id, heir)
JOIN ib_instruments n ON n.id = i.heir AND n.currency = 'INR'
    AND n.asset_class = ANY(CAST(:classes AS text[]))
JOIN ib_prices p ON p.instrument_id = i.id AND {USABLE.format("p")}
    AND p.price_date >= CAST(:since AS date) AND p.price_date <= CAST(:day AS date)
ORDER BY i.heir, p.price_date, {RANK.format("p")}, (p.instrument_id <> i.heir)
""")  # noqa: S608 - only the constants above

# The prices just loaded and the next one after each, compared with the price before.
FALLS = text("""
WITH loaded AS (
    SELECT * FROM unnest(CAST(:ids AS uuid[]), CAST(:days AS date[])) AS l(id, day)
), target AS (
    SELECT id, day FROM loaded
    UNION
    SELECT l.id, x.price_date FROM loaded l CROSS JOIN LATERAL (
        SELECT price_date FROM ib_prices
        WHERE instrument_id = l.id AND source = :source AND price_date > l.day
        ORDER BY price_date LIMIT 1
    ) x
), judged AS (
    SELECT t.id, t.day, b.price_date AS before_day, b.close AS before
    FROM target t LEFT JOIN LATERAL (
        SELECT price_date, close FROM ib_prices
        WHERE instrument_id = t.id AND source = :source AND price_date < t.day
        ORDER BY price_date DESC LIMIT 1
    ) b ON true
), new AS (
    SELECT p.instrument_id, p.price_date,
        CASE WHEN p.close < j.before * CAST(:floor AS numeric) THEN j.before_day END AS fell_from
    FROM judged j JOIN ib_prices p
        ON p.instrument_id = j.id AND p.price_date = j.day AND p.source = :source
)
UPDATE ib_prices p SET fell_from = new.fell_from FROM new
WHERE p.instrument_id = new.instrument_id AND p.price_date = new.price_date
    AND p.source = :source AND p.fell_from IS DISTINCT FROM new.fell_from
""")


async def mark_falls(db: AsyncSession, source: str, loaded: list[tuple[uuid.UUID, date]]) -> None:
    """Mark the loaded prices that are more than MAX_FALL below the price before them."""
    await db.execute(
        FALLS,
        {"ids": [i for i, _ in loaded], "days": [d for _, d in loaded], "source": source,
         "floor": 1 - MAX_FALL},
    )  # fmt: skip


def _family(
    held: set[uuid.UUID], merged: dict[uuid.UUID, uuid.UUID]
) -> tuple[dict[uuid.UUID, uuid.UUID], dict[uuid.UUID, uuid.UUID]]:
    """(what each held instrument became, every instrument whose prices count for one of those)."""
    heir_of = {key: survivor(key, merged) for key in held}
    heirs = set(heir_of.values())
    owners = {key: key for key in heirs}
    owners |= {key: heir for key in merged if (heir := survivor(key, merged)) in heirs}
    return heir_of, owners


async def closes_for(
    db: AsyncSession,
    held: set[uuid.UUID],
    since: date,
    day: date,
    merged: dict[uuid.UUID, uuid.UUID],
) -> dict[uuid.UUID, list[Close]]:
    """Every price of the held instruments from `since` to `day`, in the order of the days."""
    if not held:
        return {}
    heir_of, owners = _family(held, merged)
    rows = await db.execute(
        CLOSES,
        {"ids": list(owners), "owners": list(owners.values()), "classes": list(PRICED_CLASSES),
         "since": since, "day": day},
    )  # fmt: skip
    found: dict[uuid.UUID, list[Close]] = {}
    for heir, on, value, origin, fell_from in rows.tuples():
        found.setdefault(heir, []).append(Close(on, value, origin, fell_from))
    return {key: found[heir] for key, heir in heir_of.items() if heir in found}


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
    heir_of, owners = _family({key for key, _ in wanted}, await merges(db))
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
