"""The reconciliation with the old workbook (PLAN.md §26.6), on the golden clients (§26.3).
No database: the filled template is checked as it is. Synthetic data only."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from app.cli import main
from app.core.config import get_settings
from app.reconcile.compare import PMS_CLASSES, PMS_SHEETS, Actual, Outcome, Status, reconcile
from app.reconcile.sheets import expected_sheet, read_expected
from app.reconcile.sources import ReconcileError, from_file
from app.template.spec import LoadedSpec, load_spec
from app.template.writer import TemplateRequest, write_template
from tests.golden_files import NAMES, fill_expected, filled, golden

DAY = date(2026, 12, 25)
REFERENCE = "reference_shape"


def loader(version: str) -> LoadedSpec:
    return load_spec(get_settings().template_spec_dir, version)


@pytest.fixture(scope="module")
def blank() -> bytes:
    return write_template(loader("IB-T1.0"), TemplateRequest(client_code="CCL-000001"))


_READ: dict[str, Actual] = {}  # the same cells always give the same (frozen) result


def _actual(blank: bytes, data: dict[str, Any]) -> Actual:
    key = json.dumps(data["cells"], sort_keys=True)
    if key not in _READ:
        _READ[key], errors = from_file(filled(blank, data["cells"]), loader, DAY)
        assert errors == []
    return _READ[key]


def _open(outcome: Outcome) -> list[tuple[str, str, str, Status]]:
    fine = (Status.AGREES, Status.NOTED, Status.SKIPPED)
    return [(c.group, c.item, c.measure, c.status) for c in outcome.checks if c.status not in fine]


def _edit(data: bytes, changes: dict[tuple[str, str], Any]) -> bytes:
    wb = load_workbook(BytesIO(data))
    for (sheet, cell), value in changes.items():
        wb[sheet][cell] = value
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


@pytest.mark.parametrize("name", NAMES)
def test_a_golden_file_gives_the_expected_totals(blank: bytes, name: str) -> None:
    data = golden(name)
    actual = _actual(blank, data)
    assert len(actual.lines) == data["expected"]["lines"]
    sheet = read_expected(fill_expected(expected_sheet(actual), data["expected"]))
    outcome = reconcile(actual, sheet)
    assert _open(outcome) == []
    assert outcome.passed
    # Not only within the tolerance: these are exact.
    assert {c.difference for c in outcome.checks if c.group != "PMS Summary"} <= {None, Decimal(0)}


def test_the_reference_shape_is_the_one_of_the_plan(blank: bytes) -> None:
    actual = _actual(blank, golden(REFERENCE))
    assert (len(actual.accounts), sum(a.is_advised for a in actual.accounts)) == (13, 10)
    outside = [ln for ln in actual.lines if not ln.advised]
    assert len({ln.account for ln in outside}) == 5  # three memo accounts, two with outside lines
    noted = [c for c in reconcile(actual, read_expected(expected_sheet(actual))).checks
             if c.status is Status.NOTED]  # fmt: skip
    assert [c.item for c in noted] == ["PMS-2"]


def test_an_empty_sheet_does_not_pass_and_shows_no_figure_of_intelbook(blank: bytes) -> None:
    actual = _actual(blank, golden(REFERENCE))
    sheet = expected_sheet(actual)
    wb = load_workbook(BytesIO(sheet))
    for name in ("Accounts", "Sleeves", "Totals"):
        assert all(c.value is None for row in wb[name].iter_rows(min_row=2, min_col=2) for c in row)
    assert wb.properties.creator == "CREST"
    outcome = reconcile(actual, read_expected(sheet))
    assert not outcome.passed
    # Leaving out everything on purpose proves nothing either.
    skipped = {(s, f"{c}{r}"): "n/a" for s, cols, n in
               (("Accounts", "CDE", 13), ("Sleeves", "BCD", 7), ("Totals", "BCD", 2))
               for c in cols for r in range(2, n + 2)}  # fmt: skip
    flags = {("Accounts", f"B{r}"): "Y" if r < 12 else "N" for r in range(2, 15)}
    outcome = reconcile(actual, read_expected(_edit(sheet, {**skipped, **flags})))
    assert not outcome.passed
    needed = [(c.group, c.measure) for c in outcome.checks if c.status is Status.BLANK]
    assert Counter(needed) == {
        ("Accounts", "value"): 13, ("Sleeves", "value"): 7,
        ("Totals", "invested"): 1, ("Totals", "value"): 1, ("Totals", "pnl"): 1,
    }  # fmt: skip


@pytest.mark.parametrize(
    ("change", "found"),
    [
        # Just beyond 0.1% of 5,25,000, on one account: nothing else is touched.
        ({("Accounts", "C2"): 525526}, ("Accounts", "DM-1", "invested", Status.DIFFERS)),
        ({("Accounts", "E2"): 55749.5}, ("Accounts", "DM-1", "pnl", Status.DIFFERS)),
        ({("Accounts", "D2"): None}, ("Accounts", "DM-1", "value", Status.BLANK)),
        ({("Accounts", "B12"): "Y"}, ("Accounts", "MEMO-1", "advised", Status.DIFFERS)),
        ({("Accounts", "B2"): None}, ("Accounts", "DM-1", "advised", Status.BLANK)),
        # The advised total with the outside holding of DM-1 left in.
        ({("Totals", "C2"): 4628650.67}, ("Totals", "Advised total", "value", Status.DIFFERS)),
        ({("Sleeves", "B2"): 0}, ("Sleeves", "Core Equity", "invested", Status.DIFFERS)),
    ],
)
def test_one_wrong_figure_is_found(
    blank: bytes, change: dict[tuple[str, str], Any], found: tuple[str, str, str, Status]
) -> None:
    data = golden(REFERENCE)
    actual = _actual(blank, data)
    sheet = fill_expected(expected_sheet(actual), data["expected"])
    outcome = reconcile(actual, read_expected(_edit(sheet, change)))
    assert _open(outcome) == [found]
    assert not outcome.passed


def test_the_tolerance_is_a_tenth_of_a_percent_or_one_rupee(blank: bytes) -> None:
    data = golden(REFERENCE)
    actual = _actual(blank, data)
    sheet = fill_expected(expected_sheet(actual), data["expected"])
    near = {("Accounts", "C2"): 525525, ("Accounts", "E14"): -1}  # MEMO-3 has a P&L of zero
    assert reconcile(actual, read_expected(_edit(sheet, near))).passed
    far = {("Accounts", "E14"): -1.01}
    assert not reconcile(actual, read_expected(_edit(sheet, far))).passed


def test_accounts_and_sleeves_missing_on_one_side(blank: bytes) -> None:
    data = golden("one_account")
    actual = _actual(blank, data)
    sheet = fill_expected(expected_sheet(actual), data["expected"])
    change = {("Accounts", "A2"): "ACC-2", ("Sleeves", "A2"): "Global"}
    other = reconcile(actual, read_expected(_edit(sheet, change)))
    assert {(c.item, c.status) for c in other.checks if c.measure in ("account", "sleeve")} == {
        ("ACC-2", Status.NOT_IN_INTELBOOK), ("ACC-1", Status.NOT_IN_SHEET),
        ("Global", Status.NOT_IN_INTELBOOK), ("Core Equity", Status.NOT_IN_SHEET),
    }  # fmt: skip


def test_figures_of_the_advised_holdings_only(blank: bytes) -> None:
    """The Dashboard may leave the outside holdings out of the account's own total."""
    data = golden(REFERENCE)
    actual = _actual(blank, data)
    sheet = fill_expected(expected_sheet(actual), data["expected"])
    change = {
        ("Accounts", "C2"): 495000, ("Accounts", "D2"): 417250.5,
        ("Accounts", "E2"): -77749.5, ("Accounts", "F2"): "Y",
    }  # fmt: skip
    assert reconcile(actual, read_expected(_edit(sheet, change))).passed
    change[("Accounts", "F2")] = "N"
    assert len(_open(reconcile(actual, read_expected(_edit(sheet, change))))) == 3


def test_a_pms_that_does_not_tie_out(blank: bytes) -> None:
    data = golden("pms_and_funds")
    pms = data["cells"]["PMS Summary"][0]["set"]
    outcome = None
    for total, status in ((251250, Status.AGREES), (251300, Status.DIFFERS)):  # 0.5%
        pms["Total Portfolio Value (₹)"] = total
        actual = _actual(blank, data)
        sheet = fill_expected(expected_sheet(actual), data["expected"])
        outcome = reconcile(actual, read_expected(sheet))
        assert [c.status for c in outcome.checks if c.group == "PMS Summary"] == [status]
        assert outcome.passed is (status is Status.AGREES)
    del data["cells"]["PMS Summary"]
    actual = _actual(blank, data)
    outcome = reconcile(actual, read_expected(fill_expected(expected_sheet(actual),
                                                            data["expected"])))  # fmt: skip
    assert _open(outcome) == [("PMS Summary", "PMS-9", "value", Status.UNCHECKED)]


def test_single_holdings_are_compared_within_a_rupee(blank: bytes) -> None:
    data = golden("pms_and_funds")
    actual = _actual(blank, data)
    sheet = fill_expected(expected_sheet(actual), data["expected"])
    # The fund held in two folios, written once or as two rows.
    row = ("mf-9", "dovetail  index fund", 15501, 18750, 3250)
    once = {("Holdings", f"{c}2"): v for c, v in zip("ABCDE", row, strict=True)}
    assert reconcile(actual, read_expected(_edit(sheet, once))).passed
    twice = {("Holdings", f"{c}{r}"): v for r, row in
             ((2, ("MF-9", "Dovetail Index Fund", 10000, 12500, 2500)),
              (3, ("MF-9", "Dovetail Index Fund", 5500, 6250, 750)))
             for c, v in zip("ABCDE", row, strict=True)}  # fmt: skip
    assert reconcile(actual, read_expected(_edit(sheet, twice))).passed
    wrong = {**once, ("Holdings", "C2"): 15501.01}
    assert _open(reconcile(actual, read_expected(_edit(sheet, wrong)))) == [
        ("Holdings", "MF-9: dovetail index fund", "invested", Status.DIFFERS)
    ]
    # An account that is listed must be listed in full.
    part = {("Holdings", f"{c}2"): v for c, v in
            zip("ABCDE", ("PMS-9", "Bank balance", "n/a", 10000, "n/a"), strict=True)}  # fmt: skip
    assert _open(reconcile(actual, read_expected(_edit(sheet, part)))) == [
        ("Holdings", "PMS-9: Larkspur Foods", "holding", Status.NOT_IN_SHEET)
    ]


def test_only_the_latest_date_of_an_account_counts(blank: bytes) -> None:
    data = golden("one_account")
    rows = data["cells"]["Equity"]
    rows.append({"row": 5, "set": {**rows[0]["set"], "As-of Date": "2026-10-31"}})
    actual = _actual(blank, data)
    assert len(actual.lines) == 2
    earlier, _ = from_file(filled(blank, data["cells"]), loader, date(2026, 11, 1))
    assert [ln.value for ln in earlier.lines] == [Decimal(61000)]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({("Accounts", "C2"): "secret text"}, "Accounts row 2, Invested (₹): this is not a number"),
        ({("Accounts", "B2"): "perhaps"}, "Accounts row 2, Advised account: write Y or N"),
        ({("Accounts", "A3"): "acc-1", ("Accounts", "C3"): 1}, "Accounts row 3: this one is"),
        ({("Sleeves", "A1"): "Group"}, "Sleeves: the column titles were changed"),
        ({("Holdings", "A2"): '=T("secret")'}, "Holdings row 2: a formula here gives no value"),
        ({("Totals", "A2"): "Grand total"}, "Totals: only 'Advised total' and 'Memo total'"),
        ({("Holdings", "A2"): "ACC-1"}, "Holdings row 2: the account code and the holding"),
    ],
)
def test_a_sheet_that_cannot_be_read_names_the_place_only(
    blank: bytes, change: dict[tuple[str, str], Any], message: str
) -> None:
    sheet = expected_sheet(_actual(blank, golden("one_account")))
    with pytest.raises(ReconcileError) as caught:
        read_expected(_edit(sheet, change))
    assert message in str(caught.value) and "secret" not in str(caught.value)


def test_the_command_prints_no_client_data(
    blank: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = golden(REFERENCE)
    template, sheet, out = (str(tmp_path / f"{n}.xlsx") for n in ("t", "expected", "report"))
    Path(template).write_bytes(filled(blank, data["cells"]))
    make = ["reconcile-sheet", "--file", template, "--out", sheet]
    assert main(make) == 0
    assert main(make) == 2  # a sheet that may be filled in is never written over
    compare = ["reconcile", "--file", template, "--expected", sheet, "--out", out]
    assert main(compare) == 1  # nothing filled in yet
    right = fill_expected(Path(sheet).read_bytes(), data["expected"])
    Path(sheet).write_bytes(right)
    assert main(compare) == 0
    Path(sheet).write_bytes(_edit(right, {("Accounts", "C2"): 1}))
    assert main(compare) == 1
    kept = Path(sheet).read_bytes()
    other = tmp_path / "other.xlsx"
    other.write_bytes(kept)
    for taken in (sheet, template, str(other)):  # only an earlier report is written over
        assert main([*compare[:-1], taken]) == 2
    assert Path(sheet).read_bytes() == other.read_bytes() == kept
    with pytest.raises(SystemExit):
        main([*compare, "Family Name.xlsx"])
    shown = capsys.readouterr()
    text = shown.out + shown.err
    assert "Family Name" not in text
    assert "PASSED" in text and "Differs: 1" in text
    secrets = [data["cells"]["Client"][0]["set"]["Client Name"], str(tmp_path)]
    secrets += list(data["expected"]["accounts"]) + list(data["expected"]["sleeves"])
    secrets += [v[m] for v in data["expected"]["accounts"].values() for m in ("invested", "value")]
    # "PMS" is also the name of the part, and a zero or a small number is a count.
    leaked = [s for s in secrets if s != "PMS" and len(s) > 3 and s in text]
    assert leaked == []
    report = load_workbook(out)
    assert report["Result"]["B1"].value == "NOT PASSED"
    rows = [[c.value for c in r] for r in report["Comparison"].iter_rows(min_row=2)]
    wrong = [r for r in rows if r[3] == "Differs"]
    assert [r[:7] for r in wrong] == [
        ["Accounts", "DM-1", "Invested", "Differs", 1, 525000, 524999]
    ]


def test_errors_of_the_template_stop_it_from_passing(
    blank: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = golden("one_account")
    template, sheet, out = (str(tmp_path / f"{n}.xlsx") for n in ("t", "expected", "report"))
    Path(template).write_bytes(filled(blank, data["cells"]))
    assert main(["reconcile-sheet", "--file", template, "--out", sheet]) == 0
    Path(sheet).write_bytes(fill_expected(Path(sheet).read_bytes(), data["expected"]))
    data["cells"]["Holders"][0]["set"]["PAN"] = "not a PAN"
    Path(template).write_bytes(filled(blank, data["cells"]))
    assert main(["reconcile", "--file", template, "--expected", sheet, "--out", out]) == 1
    text = capsys.readouterr().out
    assert "Errors in the template that stop its upload: 1" in text and "not a PAN" not in text
    assert "Template errors" in load_workbook(out).sheetnames


def test_a_pms_account_without_its_product_is_an_error(blank: bytes) -> None:
    """The commit refuses it, so a file that has one is not ready."""
    data = golden("pms_and_funds")
    del data["cells"]["Accounts"][0]["set"]["Product"]
    _, errors = from_file(filled(blank, data["cells"]), loader, DAY)
    assert [(i.sheet, i.row) for i in errors] == [("Accounts", 2)]


@pytest.mark.parametrize(
    ("sheet", "change", "place"),
    [
        ("Accounts", {"Closed On": "2026-12-01"}, ("Accounts", 2)),  # still Active
        ("Accounts", {"Closed On": "2099-12-01", "Status": "closed"}, ("Accounts", 2)),
        ("PMS Summary", None, ("PMS Summary", 3)),  # the same row twice
    ],
)
def test_what_the_commit_refuses_is_an_error(
    blank: bytes, sheet: str, change: dict[str, str] | None, place: tuple[str, int]
) -> None:
    data = golden("pms_and_funds")
    rows = data["cells"][sheet]
    if change is None:
        rows.append({"row": 3, "set": rows[0]["set"]})
    else:
        rows[0]["set"].update(change)
    _, errors = from_file(filled(blank, data["cells"]), loader, DAY)
    assert place in [(i.sheet, i.row) for i in errors]


def test_sleeves_that_differ_in_capitals_are_one(blank: bytes) -> None:
    data = golden("pms_and_funds")
    data["cells"]["Accounts"][0]["set"]["Sleeve"] = "Mutual funds"
    actual = _actual(blank, data)
    assert len(read_expected(expected_sheet(actual)).sleeves) == 1


def test_an_excel_warning_does_not_show_an_amount(blank: bytes, tmp_path: Path) -> None:
    """In a process of its own, as a person runs it: pytest takes the warnings for itself."""
    data = golden("one_account")
    wb = load_workbook(BytesIO(expected_sheet(_actual(blank, data))))
    wb["Accounts"]["D2"].value, wb["Accounts"]["D2"].number_format = 52512345, "dd-mmm-yyyy"
    wb.save(tmp_path / "expected.xlsx")
    (tmp_path / "t.xlsx").write_bytes(filled(blank, data["cells"]))
    args = ["reconcile", "--file", "t.xlsx", "--expected", "expected.xlsx", "--out", "r.xlsx"]
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "app.cli", *args], cwd=tmp_path, capture_output=True, text=True,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])}, check=False,
    )  # fmt: skip
    assert done.returncode in (1, 2), done.stderr
    assert "52512345" not in done.stdout + done.stderr


def test_a_line_added_in_the_portal_counts_in_the_pms_tie_out() -> None:
    assert PMS_CLASSES["equity"] in PMS_SHEETS and PMS_CLASSES["cash"] in PMS_SHEETS
    spec = loader("IB-T1.0").spec.sheet_asset_classes
    assert set(PMS_CLASSES) == {c for s in PMS_SHEETS for c in spec[s]}
    assert all(c in spec[s] for c, s in PMS_CLASSES.items())
