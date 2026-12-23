"""A holdings row as it is stored (PLAN.md §18.5, §9.4): the fields of an `ib_holding_lines` row
and, for an instrument that is to be created, of its `ib_instruments` row. Pure: the amounts are
worked out the same way the change-set builder compares them."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.template.normalise import EMPTY_MARKS

ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
# Columns that become fields of the line itself or of the instrument; the rest go to `extra`.
CORE = frozenset(
    {
        "account_code", "as_of_date", "instrument_name", "isin", "exchange_symbol",
        "isin_or_ticker", "quantity", "avg_cost", "price", "invested", "market_value",
        "currency", "fx_rate", "is_advised", "source_text", "notes", "is_listed",
        "global_type", "cash_type", "sector", "crest_view", "amfi_code", "plan", "option",
        "category", "realised_pnl_reported", "expense_ratio",
    }
)  # fmt: skip
# Fields of the line itself that are compared like the columns in `extra`.
ALSO_COMPARED = ("notes", "source_text", "realised_pnl_reported")
# Kept in `extra`, but a difference is not a change of the line: the first two describe the
# instrument, the others tell two lines apart (see slot_of).
NOT_COMPARED = frozenset({"etf_type", "trust_type", "folio", "maturity_date"})
INR_SHEETS = frozenset({"Cash & Others"})  # amounts are in rupees already


class CommitError(ValueError):
    """A row that cannot be stored as it is."""


def _num(value: Any) -> Decimal | None:
    return value if isinstance(value, Decimal) else None


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def identifier(values: Mapping[str, Any]) -> str | None:
    for key in ("isin", "isin_or_ticker", "exchange_symbol", "amfi_code"):
        found = values.get(key)
        if isinstance(found, str) and found.strip():
            return found.strip()
    return None


def slot_of(sheet: str | None, folio: Any, maturity: Any, name: Any = None) -> str:
    """What tells two lines of one instrument apart in one account and date (E-240): the folio
    of a mutual fund; the maturity date and the description of a cash or deposit line. Empty for
    any other line, so a second line of the same instrument there is still a duplicate. A blank
    and a missing value agree."""
    if sheet == "Mutual Funds":
        return re.sub(r"\s+", "", str(folio)).casefold() if folio not in (None, "") else ""
    if sheet == "Cash & Others":
        day = str(maturity)[:10] if maturity not in (None, "") else ""
        text = re.sub(r"[^0-9a-z]+", " ", str(name or "").casefold()).strip()
        return f"{day}~{text}" if day or text else ""
    return ""


LIMITS = {
    "quantity": 10**16, "avg_cost": 10**12, "invested": 10**16, "market": 10**16, "fx": 10**6,
    "realised_pnl": 10**16,
}  # fmt: skip
SECTOR_LENGTH = 300  # what the Instruments page accepts


def _within(sheet: str, row: int, **amounts: Decimal | None) -> None:
    """The database keeps limited digits; a larger number is refused with the row named, not
    left to fail inside the transaction."""
    for name, value in amounts.items():
        if value is None:
            continue
        if name == "fx" and value <= 0:
            raise CommitError(f"{sheet} row {row}: the FX rate must be above zero.")
        if abs(value) >= LIMITS[name]:
            raise CommitError(f"{sheet} row {row}: the {name.replace('_', ' ')} is too large.")


def sector_of(sheet: str, row: int, values: Mapping[str, Any]) -> str | None:
    """The Sector typed on the row. A dash or "NA" means none: the sector is stored on the
    instrument, which every client shares."""
    text = str(values.get("sector") or "").strip()
    if text.lower() in EMPTY_MARKS:
        return None
    if len(text) > SECTOR_LENGTH:
        raise CommitError(f"{sheet} row {row}: the sector is too long.")
    return text


def line_fields(
    sheet: str, row: int, values: Mapping[str, Any], account_advised: bool | None
) -> dict[str, Any]:
    """The columns of the holding line. A foreign amount with no rate cannot be stored in
    rupees and is refused (the template makes the rate required, so this is a safeguard)."""
    quantity, avg_cost = _num(values.get("quantity")), _num(values.get("avg_cost"))
    invested = _num(values.get("invested"))
    if invested is None and quantity is not None and avg_cost is not None:
        invested = quantity * avg_cost
    market = _num(values.get("market_value")) or Decimal(0)
    currency = values.get("currency") or "INR"
    given = _num(values.get("fx_rate"))
    if sheet in INR_SHEETS:
        fx = Decimal(1)  # the amounts are rupees whatever the currency column says
    elif given is None and currency != "INR":
        raise CommitError(f"{sheet} row {row}: a {currency} amount needs an FX rate.")
    else:
        fx = given or Decimal(1)
    advised = values.get("is_advised")
    if not isinstance(advised, bool):
        advised = bool(account_advised)
    invested_inr = invested * fx if invested is not None else None
    market_inr = market * fx
    extra = {k: _json(v) for k, v in values.items() if k not in CORE and v is not None and v != ""}
    _within(
        sheet, row, quantity=quantity, avg_cost=avg_cost, invested=invested, market=market, fx=fx
    )
    realised = _num(values.get("realised_pnl_reported"))
    _within(sheet, row, realised_pnl=realised)
    fields: dict[str, Any] = {
        "raw_name": (str(values.get("instrument_name") or "").strip() or None),
        "raw_identifier": identifier(values),
        "source_sheet": sheet,
        "source_row": row,
        "quantity": quantity if quantity is not None else Decimal(1),
        "avg_cost": avg_cost,
        "currency": currency,
        "fx_rate": fx,
        "invested_native": invested,
        "price_native": _num(values.get("price")),
        "market_value_native": market,
        "invested_inr": invested_inr,
        "market_value_inr": market_inr,
        "unrealised_pnl_inr": market_inr - invested_inr if invested_inr is not None else None,
        "realised_pnl_reported": realised,
        "is_advised": advised,
        "source_text": values.get("source_text") or None,
        "notes": values.get("notes") or None,
        "extra": extra or None,
    }
    return fields


def new_instrument_fields(sheet: str, row: int, values: Mapping[str, Any]) -> dict[str, Any]:
    """What is known about an instrument the person chose to create. It is stored as
    unverified; an Admin checks it later."""
    name = str(values.get("instrument_name") or "").strip()
    if not name:
        raise CommitError(f"{sheet}: an instrument needs a name.")
    trust = str(values.get("trust_type") or name).casefold()
    asset_class = {
        "Mutual Funds": "mutual_fund",
        "ETFs": "etf",
        "REITs & InvITs": "invit" if "invit" in trust else "reit",
    }.get(sheet)
    if sheet == "Equity":
        asset_class = "equity" if values.get("is_listed") is not False else "unlisted_equity"
    elif sheet == "Global & Offshore":
        asset_class = str(values.get("global_type") or "other")
    elif sheet == "Cash & Others":
        asset_class = str(values.get("cash_type") or "cash")
    ident = values.get("isin") or values.get("isin_or_ticker")
    isin = str(ident).strip().upper() if isinstance(ident, str) else None
    ticker = None
    if isin is not None and not ISIN.match(isin):
        ticker, isin = isin, None
    fields: dict[str, Any] = {
        "name": name,
        "asset_class": asset_class or "other",
        "isin": isin,
        "ticker": ticker,
        "currency": values.get("currency") if sheet != "Cash & Others" else None,
        "sector": sector_of(sheet, row, values),
        "plan": values.get("plan") if values.get("plan") in ("direct", "regular") else None,
        "option": values.get("option") if values.get("option") in ("growth", "idcw") else None,
        "amfi_code": values.get("amfi_code") or None,
        "status": "unverified",
        "source": "upload",
    }
    return {k: v for k, v in fields.items() if v is not None}
