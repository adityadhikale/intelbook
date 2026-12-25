"""The golden clients (PLAN.md §26.3): made up, filled into a real template. Their expected totals
were added up apart from IntelBook's own code. Four files in tests/golden/."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from app.reconcile.sheets import ADVISED, AMOUNTS, MEMO
from tests.fill_template import fill

FOLDER = Path(__file__).parent / "golden"
NAMES = sorted(p.stem for p in FOLDER.glob("*.json"))
ORDER = ("invested", "value", "pnl")


def golden(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FOLDER / f"{name}.json").read_text(encoding="utf-8"))
    return data


def filled(blank: bytes, cells: dict[str, Any]) -> bytes:
    wb = load_workbook(BytesIO(blank))
    fill(wb, cells)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def fill_expected(sheet: bytes, expected: dict[str, Any]) -> bytes:
    """What a person would type into the empty sheet from the old workbook."""
    wb = load_workbook(BytesIO(sheet))
    parts = {
        "Accounts": expected["accounts"],
        "Sleeves": expected["sleeves"],
        "Totals": {ADVISED: expected["advised"], MEMO: expected["memo"]},
    }
    for name, wanted in parts.items():
        ws = wb[name]
        at = {str(c.value): c.column for c in ws[1]}
        for row in range(2, 2 + len(wanted)):
            figures = wanted[ws.cell(row, 1).value]
            for header, measure in zip(AMOUNTS, ORDER, strict=True):
                ws.cell(row, at[header]).value = float(figures[measure])
            if name == "Accounts":
                ws.cell(row, 2).value = "Y" if figures["advised"] else "N"
    out = BytesIO()
    wb.save(out)
    return out.getvalue()
