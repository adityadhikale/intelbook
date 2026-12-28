"""Readers for published market-data files (PLAN.md §13). Text in, rows out; no database and no
network.

NSE and BSE publish their daily closes in the same layout (the "UDiFF" bhavcopy); AMFI publishes
all fund NAVs in one `;` separated file. Rates, benchmark values and holidays are read from a
simple CSV whose columns are given below. Columns are found by name: when a publisher renames
one, the file is refused with a clear message instead of loading wrong figures.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

MAX_UNPACKED = 60 * 1024 * 1024
ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CURRENCY = re.compile(r"^[A-Z]{3}$")
DATE_FORMATS = ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y")
# One share can trade in several series on a day. The normal market comes first; among other
# series (and the BSE groups) the one with the largest traded quantity is taken.
FIRST_SERIES = ("EQ", "BE")


class MarketFileError(Exception):
    """The file is not what it should be. The text is safe to show."""


@dataclass(frozen=True)
class PriceRow:
    day: date
    close: Decimal
    isins: tuple[str, ...]
    # NSE symbol, BSE code or AMFI scheme code. Empty for an NSE row outside the normal market:
    # a company's bonds and warrants carry the symbol of its share.
    code: str


@dataclass(frozen=True)
class NamedValue:
    """A rate (name = currency) or a benchmark value (name = benchmark)."""

    day: date
    name: str
    value: Decimal


@dataclass(frozen=True)
class Holiday:
    day: date
    description: str


def file_text(data: bytes) -> str:
    """The text of a file, or of the only file inside a ZIP."""
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                (item,) = [i for i in archive.infolist() if not i.is_dir()]
                if item.file_size > MAX_UNPACKED:
                    raise MarketFileError("The file inside the ZIP is too large.")
                with archive.open(item) as inside:
                    data = inside.read(MAX_UNPACKED + 1)
        except MarketFileError:
            raise
        except (ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError):
            raise MarketFileError("The ZIP must hold exactly one readable file.") from None
    if len(data) > MAX_UNPACKED:
        raise MarketFileError("The file is too large.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def read_date(value: str) -> date:
    for layout in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), layout).date()
        except ValueError:
            continue
    raise MarketFileError(f"'{value[:20]}' is not a date. Use YYYY-MM-DD.")


def _number(value: str) -> Decimal | None:
    try:
        number = Decimal(value.strip().replace(",", ""))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _rows(
    text: str, wanted: tuple[str, ...], delimiter: str = ",", *, by_hand: bool = False
) -> Iterator[dict[str, str]]:
    """Rows as {column: text}, from the first line that has every wanted column. In a file made
    by hand every line must fit the header; published files also have headings and gaps."""
    header: list[str] | None = None
    # AMFI's file does not quote, so a quote mark in a name is an ordinary character there.
    lines = csv.reader(
        io.StringIO(text),
        delimiter=delimiter,
        quoting=csv.QUOTE_NONE if delimiter == ";" else csv.QUOTE_MINIMAL,
    )
    for row in lines:
        cells = [c.strip() for c in row]
        if header is None:
            if {w.lower() for w in wanted} <= {c.lower() for c in cells}:
                header = [c.lower() for c in cells]
                while by_hand and header[-1] == "":
                    header.pop()
                # A spare column would hide a number that a comma has split in two.
                if by_hand and len(header) != len(wanted):
                    raise MarketFileError(f"Use only the columns {', '.join(wanted)}.")
            continue
        if by_hand and any(cells) and (len(cells) < len(header) or any(cells[len(header) :])):
            raise MarketFileError(
                f"Line {lines.line_num} does not have {len(header)} cells like the header. "
                "Write numbers without commas."
            )
        if len(cells) >= len(header):
            yield dict(zip(header, cells, strict=False))
    if header is None:
        raise MarketFileError(f"The file has no line with the columns {', '.join(wanted)}.")


BHAVCOPY = ("TradDt", "FinInstrmTp", "FinInstrmId", "ISIN", "TckrSymb", "SctySrs", "ClsPric",
            "TtlTradgVol")  # fmt: skip


def read_bhavcopy(text: str, source: str) -> list[PriceRow]:
    """The daily closes of NSE (`source` nse) or BSE (bse), one row per ISIN."""
    best: dict[str, tuple[tuple[int, Decimal], PriceRow]] = {}
    for row in _rows(text, BHAVCOPY):
        isin, close = row["isin"].upper(), _number(row["clspric"])
        if row["fininstrmtp"] != "STK" or not ISIN.match(isin) or not close or close <= 0:
            continue
        series = row["sctysrs"]
        order = len(FIRST_SERIES) - FIRST_SERIES.index(series) if series in FIRST_SERIES else 0
        rank = (order, _number(row["ttltradgvol"]) or Decimal(0))
        if source == "nse":
            code = row["tckrsymb"].upper() if series in FIRST_SERIES else ""
        else:
            code = row["fininstrmid"]
        if isin not in best or rank > best[isin][0]:
            best[isin] = (rank, PriceRow(read_date(row["traddt"]), close, (isin,), code))
    return [found for _, found in best.values()]


AMFI = ("Scheme Code", "ISIN Div Payout/ ISIN Growth", "ISIN Div Reinvestment",
        "Net Asset Value", "Date")  # fmt: skip


def read_amfi(text: str) -> list[PriceRow]:
    """AMFI `NAVAll.txt`. Each scheme carries its own date; a closed scheme keeps its old one."""
    out = []
    # The two ISIN columns are written with and without a space after the slash.
    for row in _rows(text.replace("Payout/ISIN", "Payout/ ISIN"), AMFI, ";"):
        nav = _number(row["net asset value"])
        if not row["scheme code"].isdigit() or not nav or nav <= 0:
            continue  # "N.A.", or a fund that wrote its NAV down to nothing
        isins = (row["isin div payout/ isin growth"], row["isin div reinvestment"])
        out.append(
            PriceRow(
                read_date(row["date"]), nav, tuple(i for i in isins if ISIN.match(i)),
                row["scheme code"],
            )
        )  # fmt: skip
    return out


def read_named_values(text: str, name: str, value: str) -> list[NamedValue]:
    """CSV with Date, `name` and `value`. Every row must be right: these files are made by hand,
    and a skipped line would go unnoticed."""
    out: dict[tuple[date, str], NamedValue] = {}
    for row in _rows(text, ("Date", name, value), by_hand=True):
        if not any(row.values()):
            continue
        day, label, number = read_date(row["date"]), row[name.lower()], _number(row[value.lower()])
        if not label or number is None or number <= 0:
            raise MarketFileError(f"The row of {day} needs a {name} and a {value} above 0.")
        if (day, label.casefold()) in out:
            raise MarketFileError(f"{label} has two rows for {day}.")
        out[day, label.casefold()] = NamedValue(day, label, number)
    return list(out.values())


def read_rates(text: str) -> list[NamedValue]:
    """Date, Currency, Rate: rupees for ONE unit of the currency."""
    rows = [
        NamedValue(r.day, r.name.upper(), r.value)
        for r in read_named_values(text, "Currency", "Rate")
    ]
    for r in rows:
        if not CURRENCY.match(r.name) or r.name == "INR":
            raise MarketFileError(f"'{r.name[:10]}' is not a foreign currency code such as USD.")
    return rows


def read_benchmark_values(text: str) -> list[NamedValue]:
    """Date, Benchmark, Value."""
    return read_named_values(text, "Benchmark", "Value")


def read_holidays(text: str) -> list[Holiday]:
    """Date, Description."""
    return list(
        {
            h.day: h
            for h in (
                Holiday(read_date(row["date"]), row["description"])
                for row in _rows(text, ("Date", "Description"), by_hand=True)
                if any(row.values())
            )
        }.values()
    )
