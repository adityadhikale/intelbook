"""Loads what the matcher needs and runs it (PLAN.md §10.2 steps 9 and 10, §10.6).

Only the instruments a file mentions are read for the exact steps (by ISIN, code and alias,
in chunks). The fuzzy pool, the instruments of the sheets' asset classes, is read only when some
line was not matched exactly. Fuzzy scoring runs in a thread so a large file never stalls the
job's heartbeat.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.client import Client
from app.models.instrument import Instrument, InstrumentAlias
from app.models.setting import Setting
from app.template.matcher import (
    Candidate,
    Index,
    Line,
    Outcome,
    Override,
    Thresholds,
    Wanted,
    account_currencies,
    exact_match,
    lines_of,
    match_lines,
    wanted,
)
from app.template.reader import ReadResult

CHUNK = 5_000  # values per query: far below the driver's limit on bound parameters
SYMBOL_CHUNK = 2_000  # a symbol is bound three times (NSE, BSE, ticker): 6,000 parameters
MAX_CHAIN = 10  # merges followed (the instruments service uses the same limit)


def _chunks(values: Iterable[str], size: int = CHUNK) -> list[list[str]]:
    ordered = sorted(set(values))
    return [ordered[i : i + size] for i in range(0, len(ordered), size)]


def _candidate(i: Instrument) -> Candidate:
    exchange = i.exchange or ("NSE" if i.nse_symbol else "BSE" if i.bse_code else None)
    return Candidate(
        id=i.id, name=i.name, asset_class=i.asset_class, status=i.status, isin=i.isin,
        exchange=exchange,
    )  # fmt: skip


async def ended_in(db: AsyncSession, found: Sequence[Instrument]) -> dict[uuid.UUID, Instrument]:
    """Each instrument, or the one its merge chain ends in. A chain that ends in a deleted
    instrument or loops is left out: such a line is then matched some other way or by hand."""
    known = {i.id: i for i in found}
    for _ in range(MAX_CHAIN):
        missing = {
            i.merged_into_id
            for i in known.values()
            if i.merged_into_id is not None and i.merged_into_id not in known
        }
        if not missing:
            break
        rows = await db.execute(select(Instrument).where(Instrument.id.in_(missing)))
        loaded = list(rows.scalars())
        if not loaded:
            break
        known.update({i.id: i for i in loaded})
    final: dict[uuid.UUID, Instrument] = {}
    for i in known.values():
        current, steps = i, 0
        while current.merged_into_id is not None and steps < MAX_CHAIN:
            nxt = known.get(current.merged_into_id)
            if nxt is None:
                break
            current, steps = nxt, steps + 1
        if current.merged_into_id is None and not current.is_deleted:
            final[i.id] = current
    return final


async def load_index(db: AsyncSession, want: Wanted) -> Index:
    rows: list[Instrument] = []
    live = Instrument.is_deleted.is_(False)
    for chunk in _chunks(want.isins):
        rows += list(
            (await db.execute(select(Instrument).where(Instrument.isin.in_(chunk), live))).scalars()
        )
    for chunk in _chunks(want.symbols, SYMBOL_CHUNK):
        rows += list(
            (
                await db.execute(
                    select(Instrument).where(
                        or_(
                            Instrument.nse_symbol.in_(chunk),
                            Instrument.bse_code.in_(chunk),
                            Instrument.ticker.in_(chunk),
                        ),
                        live,
                    )
                )
            ).scalars()
        )
    for chunk in _chunks(want.amfi):
        rows += list(
            (
                await db.execute(select(Instrument).where(Instrument.amfi_code.in_(chunk), live))
            ).scalars()
        )
    # Step 3 is about names: a symbol or scheme-code alias never matches a free-text name. If a
    # spelling is a name alias of two instruments, `name` comes before `old_name`, then by id.
    alias_to: dict[str, uuid.UUID] = {}
    for chunk in _chunks(want.names):
        for normalised, instrument_id in await db.execute(
            select(InstrumentAlias.alias_normalised, InstrumentAlias.instrument_id)
            .where(
                InstrumentAlias.alias_normalised.in_(chunk),
                InstrumentAlias.alias_type.in_(("name", "old_name")),
                InstrumentAlias.is_deleted.is_(False),
            )
            .order_by(InstrumentAlias.alias_type, InstrumentAlias.id)
        ):
            alias_to.setdefault(normalised, instrument_id)
    if alias_to:
        for chunk_ids in _id_chunks(set(alias_to.values())):
            rows += list(
                (await db.execute(select(Instrument).where(Instrument.id.in_(chunk_ids)))).scalars()
            )
    ended = await ended_in(db, rows)
    # A live instrument is preferred to a merged one that carries the same ISIN or code.
    rows.sort(key=lambda i: (i.status == "merged", str(i.id)))
    by_isin: dict[str, Candidate] = {}
    by_symbol: dict[str, list[Candidate]] = {}
    by_amfi: dict[str, list[Candidate]] = {}
    for i in rows:
        target = ended.get(i.id)
        if target is None:
            continue
        cand = _candidate(target)
        if i.isin:
            by_isin.setdefault(i.isin, cand)
        for code in (i.nse_symbol, i.bse_code, i.ticker):
            if code:
                _add(by_symbol, code.strip().upper(), cand)
        if i.amfi_code:
            _add(by_amfi, i.amfi_code.strip().upper(), cand)
    by_alias: dict[str, Candidate] = {}
    for normalised, instrument_id in alias_to.items():
        target = ended.get(instrument_id)
        if target is not None:
            by_alias[normalised] = _candidate(target)
    return Index(
        by_isin=by_isin,
        by_symbol={k: tuple(v) for k, v in by_symbol.items()},
        by_amfi={k: tuple(v) for k, v in by_amfi.items()},
        by_alias=by_alias,
    )


def _add(into: dict[str, list[Candidate]], key: str, cand: Candidate) -> None:
    held = into.setdefault(key, [])
    if all(c.id != cand.id for c in held):
        held.append(cand)


def _id_chunks(ids: set[uuid.UUID]) -> list[list[uuid.UUID]]:
    ordered = sorted(ids, key=str)
    return [ordered[i : i + CHUNK] for i in range(0, len(ordered), CHUNK)]


async def load_pool(db: AsyncSession, asset_classes: set[str]) -> list[Candidate]:
    """The instruments fuzzy matching can pick from: live, not merged, of these classes."""
    if not asset_classes:
        return []
    rows = await db.execute(
        select(
            Instrument.id, Instrument.name, Instrument.asset_class, Instrument.status,
            Instrument.isin, Instrument.exchange, Instrument.nse_symbol, Instrument.bse_code,
        ).where(
            Instrument.asset_class.in_(asset_classes),
            Instrument.status != "merged",
            Instrument.is_deleted.is_(False),
        ).order_by(Instrument.name, Instrument.id)  # a fixed order: equal scores tie the same way
    )  # fmt: skip
    return [
        Candidate(
            id=r.id, name=r.name, asset_class=r.asset_class, status=r.status, isin=r.isin,
            exchange=r.exchange or ("NSE" if r.nse_symbol else "BSE" if r.bse_code else None),
        )
        for r in rows
    ]  # fmt: skip


async def _number(db: AsyncSession, key: str, default: float) -> float:
    value: Any = (
        await db.execute(select(Setting.value).where(Setting.key == key))
    ).scalar_one_or_none()
    try:
        number = float(str(value))
    except ValueError:
        return default
    return number if 0 < number <= 100 else default


async def thresholds(db: AsyncSession) -> Thresholds:
    auto = await _number(db, "fuzzy_auto_threshold", 90)
    candidate = await _number(db, "fuzzy_candidate_threshold", 75)
    return Thresholds(auto=auto, candidate=min(candidate, auto))


async def _db_currencies(
    db: AsyncSession, client: Client | None, lines: Sequence[Line]
) -> dict[str, str]:
    """Currency of this client's accounts that the lines refer to."""
    if client is None:
        return {}
    found: dict[str, str] = {}
    for chunk in _chunks({line.account_code for line in lines if line.account_code}):
        rows = await db.execute(
            select(Account.account_code, Account.currency).where(
                Account.client_id == client.id,
                Account.account_code.in_(chunk),
                Account.is_deleted.is_(False),
            )
        )
        found.update({code: currency for code, currency in rows})
    return found


async def load_overrides(
    db: AsyncSession, decisions: Mapping[tuple[str, int], Mapping[str, Any]]
) -> dict[tuple[str, int], Override]:
    """Turn saved decisions into overrides: the instrument picked (followed to the one its merge
    ended in), or a new one to create. A pick that can no longer be used is left out, so the
    line is matched again and asked about again."""
    ids = {
        uuid.UUID(str(d["instrumentId"]))
        for d in decisions.values()
        if d.get("action") == "pick" and d.get("instrumentId")
    }
    final: dict[uuid.UUID, Instrument] = {}
    if ids:
        rows = (await db.execute(select(Instrument).where(Instrument.id.in_(ids)))).scalars()
        final = await ended_in(db, list(rows))
    overrides: dict[tuple[str, int], Override] = {}
    for key, decision in decisions.items():
        if decision.get("action") == "create":
            overrides[key] = Override(None)
        elif decision.get("action") == "pick":
            target = final.get(uuid.UUID(str(decision.get("instrumentId"))))
            if target is not None:
                overrides[key] = Override(_candidate(target))
    return overrides


async def match_upload(
    db: AsyncSession,
    result: ReadResult,
    client: Client | None,
    decisions: Mapping[tuple[str, int], Mapping[str, Any]] | None = None,
) -> Outcome:
    """Match every holding line of the file and run the checks on what matched. The session is
    only read from, and its transaction is ended before the scoring starts, so no connection is
    held idle while the thread works."""
    lines = lines_of(result)
    if not lines or result.spec is None:
        return Outcome()
    index = await load_index(db, wanted(lines))
    allowed = result.spec.spec.sheet_asset_classes
    classes: set[str] = set()
    for line in lines:
        if exact_match(line, index, allowed.get(line.sheet, ())) is None:
            classes |= set(allowed.get(line.sheet, []))
    pool = await load_pool(db, classes)
    limits = await thresholds(db)
    overrides = await load_overrides(db, decisions or {})
    # The file's own Accounts sheet wins over the database, as for every other code.
    currencies = {**await _db_currencies(db, client, lines), **account_currencies(result)}
    await db.rollback()
    return await asyncio.to_thread(
        match_lines, result, lines, index, pool, limits, currencies, overrides
    )
