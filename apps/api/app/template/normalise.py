"""Cell clean-up for the upload reader (PLAN.md §10.2 step 7).

Pure functions: text is trimmed, collapsed and NFKC-normalised; numbers accept Indian and
Western grouping, brackets for negatives, the rupee sign and %; dates accept Excel dates, Excel
serial numbers and the three text forms of §9.1. Nothing here evaluates a formula.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

EXCEL_ERRORS = frozenset(
    {"#REF!", "#N/A", "#VALUE!", "#DIV/0!", "#NAME?", "#NULL!", "#NUM!", "#SPILL!", "#CALC!"}
)
EMPTY_MARKS = frozenset({"", "-", "--", "\u2014", "\u2013", "n/a", "na", "nil"})
SPACES = re.compile(r"\s+")
NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")
EXCEL_EPOCH = date(1899, 12, 30)
# Excel serials of a plausible date: 1-Jan-1950 to 31-Dec-2100.
SERIAL_MIN, SERIAL_MAX = 18264, 73415
TEXT_DATE_FORMATS = ("%d-%b-%Y", "%d/%m/%Y", "%Y-%m-%d")


class CellError(ValueError):
    """The cell cannot be read as the column's type. `kind` is number, date or excel."""

    def __init__(self, kind: str, shown: str) -> None:
        super().__init__(shown)
        self.kind = kind
        self.shown = shown


def clean_text(value: Any) -> str | None:
    """Trim, collapse runs of white space, NFKC. Blank (or only spaces) is None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "Y" if value else "N"
    if isinstance(value, datetime | date):
        return value.isoformat()
    # A code typed as 12345 comes back as 12345.0.
    text = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    text = SPACES.sub(" ", unicodedata.normalize("NFKC", text)).strip()
    return text or None


def name_key(name: Any) -> str:
    """How a record is found by its name: cleaned as a cell is read, in any capitals."""
    return (clean_text(name) or "").casefold()


def excel_error(value: Any) -> str | None:
    text = clean_text(value)
    return text.upper() if text is not None and text.upper() in EXCEL_ERRORS else None


def parse_number(
    value: Any, *, percent_format: bool = False, percent: bool = False
) -> Decimal | None:
    """A number, or None for blank. `percent`: the column is a percent column (percentage
    points); a cell formatted as % holds a fraction, so it is multiplied by 100."""
    if value is None or isinstance(value, bool):
        if isinstance(value, bool):
            raise CellError("number", str(value))
        return None
    if isinstance(value, int | float | Decimal):
        number = Decimal(str(value))
        if not number.is_finite():
            raise CellError("number", str(value))
        return number * 100 if percent and percent_format else number
    text = clean_text(value)
    if text is None or text.lower() in EMPTY_MARKS:
        return None
    shown = text
    text = text.rstrip("%").strip()
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    for mark in ("₹", "Rs.", "Rs", "INR"):
        text = text.removeprefix(mark).strip()
    if text.startswith("-"):
        negative, text = not negative, text[1:].strip()
    text = text.replace(",", "").replace(" ", "")
    if not NUMBER.match(text):
        raise CellError("number", shown)
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise CellError("number", shown) from None
    if negative:
        number = -number
    return number


def parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        if SERIAL_MIN <= value <= SERIAL_MAX:
            return EXCEL_EPOCH + timedelta(days=int(value))
        raise CellError("date", str(value))
    text = clean_text(value)
    if text is None or text.lower() in EMPTY_MARKS:
        return None
    for fmt in TEXT_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC).date()
        except ValueError:
            continue
    raise CellError("date", text)


YES = frozenset({"y", "yes", "true", "1"})
NO = frozenset({"n", "no", "false", "0"})


def parse_yes_no(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = clean_text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in YES:
        return True
    if lowered in NO:
        return False
    raise CellError("yn", text)
