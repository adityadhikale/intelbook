"""Fills a downloaded template for the browser tests (apps/web/e2e). Synthetic data only.

    uv run python -m tests.fill_template in.xlsx out.xlsx < cells.json

cells.json is {sheet: [{"row": 2 or {header: value of the row to change}, "set": {header: value}}]}.
Without "row", the labels are in column A and the values in column B (the Client sheet).
A text like 2026-11-30 is written as a date.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from typing import Any

from openpyxl import Workbook, load_workbook


def _cell(value: Any) -> Any:
    is_date = isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
    return date.fromisoformat(value) if is_date else value


def fill(wb: Workbook, cells: dict[str, Any]) -> None:
    for sheet, changes in cells.items():
        ws = wb[sheet]
        at = {str(c.value): c.column for c in ws[1] if c.value}
        for change in changes:
            row = change.get("row")
            if row is None:
                labels = {str(ws.cell(r, 1).value): r for r in range(1, ws.max_row + 1)}
                for label, value in change["set"].items():
                    ws.cell(labels[label], 2).value = _cell(value)
                continue
            if isinstance(row, dict):
                ((header, wanted),) = row.items()
                rows = range(2, ws.max_row + 1)
                (row,) = [r for r in rows if ws.cell(r, at[header]).value == wanted]
            for header, value in change["set"].items():
                ws.cell(row, at[header]).value = _cell(value)


def main(source: str, target: str) -> None:
    wb = load_workbook(source)
    fill(wb, json.loads(sys.stdin.buffer.read()))  # UTF-8, whatever the code page of the system
    wb.save(target)


if __name__ == "__main__":
    main(*sys.argv[1:])
