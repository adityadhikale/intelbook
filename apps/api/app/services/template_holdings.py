"""The holdings rows of a pre-filled template download (PLAN.md §9.5): the current version of
the latest snapshot of every active account, written back on the sheet each line came from, in
the shape the upload reads, so a download uploaded unchanged changes nothing.

"Next update" copies the same lines forward with the As-of Date left blank, and keeps the old
price and value as a note on the empty cell, so they are typed fresh."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.advisory import ClientView
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.services.instrument_matching import ended_in
from app.template.spec import Column, Sheet, TemplateSpec

REFERENCE = "_reference"  # row key: column key -> the old value, written as a note
CHUNK = 500
# Columns that hold a reference value in "next update" instead of the value itself.
REFERENCE_KEYS = ("price", "market_value")


def _label(value: Any) -> str:
    return f"{value:,.8f}".rstrip("0").rstrip(".") if isinstance(value, Decimal) else str(value)


def _typed(column: Column, value: Any) -> Any:
    """A value kept in the line's `extra` (JSON), back in the type the writer expects."""
    if value is None or value == "":
        return None
    if column.type == "date":
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None
    if column.type in ("num", "int", "pct"):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    return value


def _sheet_of(spec: TemplateSpec, holdings: dict[str, Sheet], line: HoldingLine, cls: str) -> str:
    """The sheet the line was uploaded from, else the first sheet that allows its asset class
    (a line added in the portal has no sheet)."""
    if line.source_sheet in holdings:
        return str(line.source_sheet)
    if line.currency != "INR" and "Global & Offshore" in holdings:
        return "Global & Offshore"  # the sheet with a currency and an FX rate
    # In the order of the sheets: a stored spec does not keep the order of an object.
    for sheet in spec.sheets:
        if cls in spec.sheet_asset_classes.get(sheet.name, []):
            return sheet.name
    return "Cash & Others"


def _in_list(spec: TemplateSpec, column: Column, value: Any) -> Any:
    """A coded value the dropdown knows, else "other" when the list has it, else nothing: a
    value outside the list would not read back."""
    value_list = spec.lists.get(column.list or "")
    if value_list is None or value_list.source != "enum" or column.type != "code":
        return value
    allowed = {v.value for v in value_list.values}
    if value in allowed:
        return value
    return "other" if "other" in allowed else None


def _row(
    spec: TemplateSpec,
    sheet: Sheet,
    line: HoldingLine,
    instrument: Instrument,
    account_code: str,
    as_of: date | None,
    view: str | None,
) -> dict[str, Any]:
    advised: bool = line.is_advised
    ident = instrument.isin or instrument.ticker
    values: dict[str, Any] = {
        "account_code": account_code,
        "as_of_date": as_of,
        "instrument_name": line.raw_name or instrument.name,
        "isin": instrument.isin,
        "isin_or_ticker": ident,
        "exchange_symbol": instrument.nse_symbol or instrument.bse_code or instrument.ticker,
        "amfi_code": instrument.amfi_code,
        "plan": instrument.plan,
        "option": instrument.option,
        "category": instrument.mf_category,
        "sector": instrument.sector,
        "is_listed": instrument.asset_class == "equity",
        "etf_type": instrument.sub_class,
        "trust_type": instrument.asset_class,
        "global_type": instrument.asset_class,
        "cash_type": instrument.asset_class,
        "quantity": line.quantity,
        "avg_cost": line.avg_cost,
        "invested": line.invested_native,
        "price": line.price_native,
        "market_value": line.market_value_native,
        "currency": line.currency,
        "fx_rate": line.fx_rate,
        "realised_pnl_reported": line.realised_pnl_reported,
        "is_advised": advised,
        "crest_view": view,
        "source_text": line.source_text,
        "notes": line.notes,
    }
    keys = {c.key: c for c in sheet.columns}
    for key, raw in (line.extra or {}).items():
        if key in keys:
            values[key] = _typed(keys[key], raw)
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key not in keys or value is None:
            continue
        value = _in_list(spec, keys[key], value)
        if value is not None:
            out[key] = value
    return out


async def held_holdings(
    db: AsyncSession, client_id: uuid.UUID, spec: TemplateSpec, *, next_update: bool
) -> dict[str, list[dict[str, Any]]]:
    """The holdings rows by sheet name. Raises 409 when a sheet would overflow the template."""
    holdings = {s.name: s for s in spec.sheets if s.apply == "holdings_snapshot"}
    accounts = {
        a.id: a.account_code
        for a in (
            await db.execute(
                select(Account).where(
                    Account.client_id == client_id,
                    Account.is_deleted.is_(False),
                    Account.status == "active",
                )
            )
        ).scalars()
    }
    if not accounts:
        return {}
    snapshots: dict[uuid.UUID, Snapshot] = {}
    for snap in (
        await db.execute(
            select(Snapshot)
            .where(
                Snapshot.account_id.in_(list(accounts)),
                Snapshot.status == "current",
                Snapshot.is_deleted.is_(False),
            )
            .order_by(Snapshot.account_id, Snapshot.as_of_date.desc())
        )
    ).scalars():
        snapshots.setdefault(snap.account_id, snap)  # the latest date first
    if not snapshots:
        return {}
    by_snapshot = {s.id: s for s in snapshots.values()}
    pairs: list[tuple[HoldingLine, Instrument]] = []
    ids = list(by_snapshot)
    for start in range(0, len(ids), CHUNK):
        found = await db.execute(
            select(HoldingLine, Instrument)
            .join(Instrument, Instrument.id == HoldingLine.instrument_id)
            .where(
                HoldingLine.snapshot_id.in_(ids[start : start + CHUNK]),
                HoldingLine.is_deleted.is_(False),
            )
        )
        pairs.extend((row[0], row[1]) for row in found)
    survivors = await ended_in(db, [i for _, i in pairs])
    views = {
        v.instrument_id: v.view
        for v in (
            await db.execute(
                select(ClientView).where(
                    ClientView.client_id == client_id,
                    ClientView.is_deleted.is_(False),
                    ClientView.superseded_by.is_(None),
                )
            )
        ).scalars()
    }
    rows: dict[str, list[tuple[str, str, int, dict[str, Any]]]] = {}
    for line, found_instrument in pairs:
        instrument = survivors.get(found_instrument.id)
        if instrument is None:
            continue  # a merge chain that ends nowhere: left for a person to look at
        snap = by_snapshot[line.snapshot_id]
        name = _sheet_of(spec, holdings, line, instrument.asset_class)
        row = _row(
            spec,
            holdings[name],
            line,
            instrument,
            accounts[snap.account_id],
            None if next_update else snap.as_of_date,
            views.get(instrument.id),
        )
        if next_update:
            reference = {k: _label(row.pop(k)) for k in REFERENCE_KEYS if k in row}
            if reference:
                row[REFERENCE] = reference
        rows.setdefault(name, []).append(
            (accounts[snap.account_id], instrument.name, line.source_row or 0, row)
        )
    out: dict[str, list[dict[str, Any]]] = {}
    for name, items in rows.items():
        if len(items) > spec.max_data_rows:
            raise AppError(
                409,
                f"This client has {len(items):,} lines on the {name} sheet, and the template "
                f"holds {spec.max_data_rows:,}. Download the blank template instead.",
            )
        items.sort(key=lambda t: (t[0], t[1].casefold(), t[2]))
        out[name] = [t[3] for t in items]
    return out
