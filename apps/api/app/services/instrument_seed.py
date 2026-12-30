"""Seed loaders for the instrument master (PLAN.md M6, §13 source 8): the NSE equity list, the
BSE scrip master and the AMFI scheme master.

Each parser turns one published file into `SeedRecord`s; `load_records` writes them. The files
are read from disk: this module downloads nothing. The layouts below follow the files as the
exchanges and AMFI publish them (a header row for NSE and BSE, a `;` separated text file with
category and fund-house lines for AMFI); check a fresh file against them the first time it is
loaded, because a publisher may rename a column.

Loading is repeatable. A row is matched on its ISIN. A new ISIN adds an instrument (status
`active`, source = the file). A known ISIN fills codes that are blank, and refreshes the name,
status and fund details only when the same source added it and no Admin has verified it since.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.instrument import Instrument, InstrumentAlias
from app.services.audit import AuditEvent, write_audit
from app.services.daily_values import queue_holders_of
from app.services.instruments import normalise_name

logger = logging.getLogger("intelbook.instrument_seed")

ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
BATCH = 1000
SOURCES = ("nse", "bse", "amfi")


@dataclass
class SeedRecord:
    source: str
    isin: str | None
    name: str
    asset_class: str
    nse_symbol: str | None = None
    bse_code: str | None = None
    amfi_code: str | None = None
    exchange: str | None = None
    sector: str | None = None
    mf_category: str | None = None
    fund_house: str | None = None
    plan: str | None = None
    option: str | None = None
    status: str = "active"


@dataclass
class LoadReport:
    source: str
    read: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_no_isin: int = 0
    skipped_bad_isin: int = 0
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "read": self.read,
            "created": self.created,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "skippedNoIsin": self.skipped_no_isin,
            "skippedBadIsin": self.skipped_bad_isin,
        }


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def _rows(text: str) -> Iterable[dict[str, str]]:
    """CSV rows keyed by upper-case, trimmed header names."""
    reader = csv.reader(io.StringIO(text))
    header: list[str] | None = None
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        if header is None:
            header = [cell.strip().upper() for cell in row]
            continue
        yield {header[i]: row[i].strip() for i in range(min(len(header), len(row)))}


def parse_nse(text: str) -> list[SeedRecord]:
    """NSE `EQUITY_L.csv`: SYMBOL, NAME OF COMPANY, SERIES, ..., ISIN NUMBER."""
    out: list[SeedRecord] = []
    for row in _rows(text):
        symbol = _clean(row.get("SYMBOL"))
        name = _clean(row.get("NAME OF COMPANY"))
        if not symbol or not name:
            continue
        out.append(
            SeedRecord(
                source="nse", isin=_clean(row.get("ISIN NUMBER")), name=name,
                asset_class="equity", nse_symbol=symbol.upper(), exchange="NSE",
            )
        )  # fmt: skip
    return out


def parse_bse(text: str) -> list[SeedRecord]:
    """BSE scrip master (`ListOfScrips.csv`): Security Code, Issuer Name, Security Id, Status,
    ISIN No, Industry, Instrument. Only equity rows are read."""
    out: list[SeedRecord] = []
    for row in _rows(text):
        code = _clean(row.get("SECURITY CODE"))
        name = _clean(row.get("ISSUER NAME")) or _clean(row.get("SECURITY NAME"))
        kind = (_clean(row.get("INSTRUMENT")) or "Equity").lower()
        if not code or not name or kind != "equity":
            continue
        status = "delisted" if (_clean(row.get("STATUS")) or "").lower() == "delisted" else "active"
        out.append(
            SeedRecord(
                source="bse", isin=_clean(row.get("ISIN NO")), name=name, asset_class="equity",
                bse_code=code, exchange="BSE", sector=_clean(row.get("INDUSTRY")), status=status,
            )
        )  # fmt: skip
    return out


# "Open Ended Schemes(Income)", not a fund house with a bracket such as "ABC Fund (IDF)".
CATEGORY = re.compile(r"Schemes?\s*\((.+)\)\s*$", re.IGNORECASE)


def parse_amfi(text: str) -> list[SeedRecord]:
    """AMFI `NAVAll.txt`: Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Scheme
    Name;Net Asset Value;Date. Lines without `;` are the scheme category (in brackets) or the
    fund house; both apply to the schemes under them, and a new category starts without a
    house."""
    out: list[SeedRecord] = []
    category: str | None = None
    house: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if ";" not in line:
            match = CATEGORY.search(line)
            if match:
                category, house = match.group(1).strip(), None
            else:
                house = " ".join(line.split())
            continue
        parts = [p.strip() for p in line.split(";")]
        if len(parts) < 4 or not parts[0].isdigit():
            continue  # the header row, or a malformed line
        code, payout, reinvest, name = parts[0], parts[1], parts[2], parts[3]
        isin = next((v for v in (payout, reinvest) if ISIN.match(v)), None)
        lowered = name.lower()
        option = (
            "growth" if "growth" in lowered
            else "idcw" if ("idcw" in lowered or "dividend" in lowered)
            else None
        )  # fmt: skip
        is_etf = bool(category and "etf" in category.lower()) or " etf" in lowered
        out.append(
            SeedRecord(
                source="amfi", isin=isin, name=name,
                asset_class="etf" if is_etf else "mutual_fund", amfi_code=code,
                mf_category=category, fund_house=house,
                plan="direct" if "direct" in lowered else "regular", option=option,
            )
        )  # fmt: skip
    return out


PARSERS = {"nse": parse_nse, "bse": parse_bse, "amfi": parse_amfi}
BLANK_FILL = ("nse_symbol", "bse_code", "amfi_code", "exchange", "sector", "mf_category",
              "fund_house", "plan", "option")  # fmt: skip
OWNED = ("name", "status", "mf_category", "fund_house", "plan", "option", "asset_class")


async def load_records(
    db: AsyncSession, source: str, records: list[SeedRecord], *, user_id: uuid.UUID | None = None
) -> LoadReport:
    """Write the records (commits every batch, then writes one audit row for the run)."""
    report = LoadReport(source=source, read=len(records))
    other_class: list[uuid.UUID] = []  # their daily values change
    existing: dict[str, Instrument] = {
        i.isin: i
        for i in (
            await db.execute(
                select(Instrument).where(
                    Instrument.isin.is_not(None),
                    Instrument.status != "merged",
                    Instrument.is_deleted.is_(False),
                )
            )
        ).scalars()
        if i.isin
    }
    merged_isins = set(
        (
            await db.execute(
                select(Instrument.isin).where(
                    Instrument.isin.is_not(None),
                    Instrument.status == "merged",
                    Instrument.is_deleted.is_(False),
                )
            )
        ).scalars()
    )
    aliases = {
        (a, t)
        for a, t in (
            await db.execute(
                select(InstrumentAlias.alias_normalised, InstrumentAlias.alias_type).where(
                    InstrumentAlias.is_deleted.is_(False)
                )
            )
        ).all()
    }
    pending = 0
    for rec in records:
        if not rec.isin:
            report.skipped_no_isin += 1
            continue
        if not ISIN.match(rec.isin):
            report.skipped_bad_isin += 1
            continue
        row = existing.get(rec.isin)
        if row is None and rec.isin in merged_isins:
            report.unchanged += 1  # merged into another instrument: not added back
            continue
        if row is None:
            row = Instrument(
                id=uuid.uuid4(), isin=rec.isin, name=rec.name, asset_class=rec.asset_class,
                nse_symbol=rec.nse_symbol, bse_code=rec.bse_code, amfi_code=rec.amfi_code,
                exchange=rec.exchange, sector=rec.sector, mf_category=rec.mf_category,
                fund_house=rec.fund_house,
                plan=rec.plan, option=rec.option, status=rec.status, source=rec.source,
                data_version=0, is_deleted=False, created_by=user_id,
            )  # fmt: skip
            db.add(row)
            existing[rec.isin] = row
            report.created += 1
            key = (normalise_name(rec.name), "name")
            if key[0] and key not in aliases:
                aliases.add(key)
                db.add(
                    InstrumentAlias(
                        id=uuid.uuid4(), instrument_id=row.id, alias_normalised=key[0],
                        alias_type="name", is_deleted=False, created_by=user_id,
                    )
                )  # fmt: skip
        else:
            if inspect(row).persistent:
                # Re-read under a lock: an Admin edit or merge since the start of the run counts.
                await db.refresh(row, with_for_update=True)
                if row.status == "merged":
                    report.unchanged += 1
                    continue
            changed = False
            for name in BLANK_FILL:
                if getattr(row, name) is None and getattr(rec, name) is not None:
                    setattr(row, name, getattr(rec, name))
                    changed = True
            kind = row.asset_class
            if row.source == rec.source and row.verified_by is None:
                for name in OWNED:
                    new = getattr(rec, name)
                    if new is not None and getattr(row, name) != new:
                        setattr(row, name, new)
                        changed = True
            if row.asset_class != kind:
                other_class.append(row.id)
            if changed:
                row.data_version += 1
                row.updated_by = user_id
                report.updated += 1
            else:
                report.unchanged += 1
        pending += 1
        if pending >= BATCH:
            await queue_holders_of(db, other_class)
            await db.commit()
            other_class, pending = [], 0
    await queue_holders_of(db, other_class)
    await db.commit()
    await write_audit(
        db,
        AuditEvent(
            event_type="INSTRUMENT_SEED_LOAD", entity_type="instrument", user_id=user_id,
            after_state=report.summary(),
        ),
    )  # fmt: skip
    await db.commit()
    return report
