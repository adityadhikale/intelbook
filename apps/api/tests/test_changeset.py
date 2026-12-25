"""The staged change set for the holdings sheets (PLAN.md §10.5) and the checks that compare
a file with the previous snapshot (§11.3). Pure tests, synthetic data."""

from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from app.template.changeset import (
    AccountInfo,
    ChangeSet,
    Prior,
    PriorLine,
    Tolerances,
    build_change_set,
)
from app.template.holdingline import CommitError, line_fields, sector_of, slot_of
from app.template.matcher import Candidate, LineMatch
from app.template.reader import ReadResult, read_workbook
from app.template.writer import TemplateRequest, write_template
from tests.test_template_validate import account, base, equity, holder, loader, put

PE = "pe_reported"  # a column kept in the line's `extra`
D1, D0 = date(2026, 12, 1), date(2026, 11, 1)
ALPHA = Candidate(uuid.uuid4(), "Alpha Ltd", "equity", "active")
BETA = Candidate(uuid.uuid4(), "Beta Ltd", "equity", "active")
ADVISED = {"A1": AccountInfo(None, "H1", True), "A2": AccountInfo(None, "H1", True)}


@pytest.fixture(scope="module")
def blank() -> bytes:
    return write_template(loader("IB-T1.0"), TemplateRequest(client_code="CCL-000001"))


def read(blank: bytes, change: Any) -> ReadResult:
    wb = load_workbook(BytesIO(blank))
    client = wb["Client"]
    client["B3"], client["B4"], client["B9"] = "Test Client", "family", "active"
    change(wb)
    out = BytesIO()
    wb.save(out)
    return read_workbook(out.getvalue(), loader)


def hit(sheet: str, row: int, instrument: Candidate | None) -> LineMatch:
    if instrument is None:
        return LineMatch(sheet, row, "none")
    return LineMatch(sheet, row, "matched", "isin", instrument, Decimal(100))


def line(instrument: Candidate, **values: Any) -> PriorLine:
    base_values: dict[str, Any] = {
        "quantity": Decimal(10), "avg_cost": None, "price": None, "invested": Decimal(1000),
        "market_value": Decimal(1200), "fx_rate": Decimal(1), "currency": "INR", "is_advised": True,
    }  # fmt: skip
    merged = {**base_values, **values}
    value = merged["market_value"] * merged["fx_rate"]
    return PriorLine(
        uuid.uuid4(), instrument.id, instrument.name, "Equity", "equity", merged, value, 1000
    )


def prior(day: date, *lines: PriorLine, value: int | None = None) -> Prior:
    total = Decimal(value) if value is not None else sum((ln.market_value_inr or 0) for ln in lines)
    return Prior(uuid.uuid4(), day, Decimal(1000), Decimal(total), {ln.key: ln for ln in lines})


def build(
    result: ReadResult,
    matches: list[LineMatch],
    priors: dict[tuple[str, date], Prior | None] | None = None,
    tol: Tolerances | None = None,
) -> ChangeSet:
    return build_change_set(result, matches, ADVISED, priors or {}, tol or Tolerances())


def kinds(cs: ChangeSet) -> list[tuple[str, str | None]]:
    return [(c.change_type, c.sheet) for c in cs.changes]


def codes(cs: ChangeSet) -> list[str]:
    return [i.code for i in cs.issues]


# --- added, updated, unchanged, removed ------------------------------------------------------


def test_with_no_snapshot_every_line_is_added_and_totals_are_summed(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")
        equity(wb, 3, "Beta Ltd", invested=500, market_value=700)

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)])
    assert [c.change_type for c in cs.changes] == ["added", "added"]
    (batch,) = cs.batches
    assert (batch.account_code, batch.as_of_date, batch.rows_parsed, batch.rows_matched) == (
        "A1", D1, 2, 2,
    )  # fmt: skip
    assert (batch.invested_before, batch.invested_after) == (None, Decimal(1500))
    assert (batch.value_before, batch.value_after) == (None, Decimal(1900))
    assert cs.changes[0].new_values is not None
    assert cs.changes[0].new_values["market_value"] == "1200"
    assert cs.changes[0].new_values["instrument_name"] == "Alpha Ltd"
    assert cs.changes[0].natural_key == str(ALPHA.id)


def test_a_change_in_only_an_extra_column_is_an_update(blank: bytes) -> None:
    pe = next(c for c in loader("IB-T1.0").spec.sheet("Equity").columns if c.key == PE)

    def compared(stored: Any, typed: Any) -> Any:
        def change(wb: Workbook) -> None:
            base(wb)
            equity(wb, 2, "Alpha Ltd")
            put(wb, "Equity", 2, **{PE: typed})

        old = dataclasses.replace(
            line(ALPHA), extra={PE: stored, "column_this_file_does_not_have": "kept"}
        )
        cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): prior(D1, old)})
        (found,) = cs.changes
        return found

    assert pe.type == "num"
    assert compared("21.50", 21.5).change_type == "unchanged"
    changed = compared("21.5", 22)
    assert (changed.change_type, changed.changed_fields) == ("updated", [PE])
    assert changed.old_values[PE] == "21.5" and changed.new_values[PE] == "22"
    # Excel keeps fewer digits than a formula's result has.
    assert compared("22.333333333333332", 22.33333333333333).change_type == "unchanged"
    assert compared("21.5", None).change_type == "updated"  # cleared
    assert compared(None, None).change_type == "unchanged"


def test_one_fund_in_two_folios_is_two_lines_compared_one_by_one(blank: bytes) -> None:
    fund = Candidate(uuid.uuid4(), "Beta Fund", "mutual_fund", "active")

    def change(wb: Workbook) -> None:
        base(wb)
        for row, folio, qty in ((2, "F-1", 10), (3, "F-2", 7)):
            put(wb, "Mutual Funds", row, account_code="A1", as_of_date=D1,
                instrument_name="Beta Fund", amfi_code="119551", folio=folio, quantity=qty,
                invested=1000, market_value=1200)  # fmt: skip

    def old(folio: str, qty: int) -> PriorLine:
        values = {**line(fund).values, "quantity": Decimal(qty)}
        return PriorLine(
            uuid.uuid4(), fund.id, fund.name, "Mutual Funds", "mutual_fund", values,
            Decimal(1200), Decimal(1000), slot_of("Mutual Funds", folio, None),
        )  # fmt: skip

    f1, f2, f3 = old("F-1", 10), old("F-2", 5), old("F-3", 4)  # F-3 is not in the file
    p = Prior(uuid.uuid4(), D1, Decimal(3000), Decimal(3600), {x.key: x for x in (f1, f2, f3)})
    cs = build(
        read(blank, change), [hit("Mutual Funds", 2, fund), hit("Mutual Funds", 3, fund)],
        {("A1", D1): p},
    )  # fmt: skip
    assert [(c.change_type, c.target_id) for c in cs.changes] == [
        ("unchanged", f1.id), ("updated", f2.id), ("removed", f3.id),
    ]  # fmt: skip
    assert len({c.natural_key for c in cs.changes}) == 3


def test_a_line_that_is_not_matched_yet_is_added_with_no_target(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Mystery Co")

    cs = build(read(blank, change), [hit("Equity", 2, None)])
    (c,) = cs.changes
    assert (c.change_type, c.target_id, c.natural_key) == ("added", None, "unmatched:Equity:2")
    assert cs.batches[0].rows_matched == 0
    assert cs.batches[0].value_after == Decimal(1200)  # it still counts towards the total


def test_unchanged_updated_and_removed_against_the_snapshot(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")  # identical to the snapshot
        equity(wb, 3, "Beta Ltd", quantity=12, market_value=1500)  # changed

    gamma = Candidate(uuid.uuid4(), "Gamma Ltd", "equity", "active")
    p = prior(D1, line(ALPHA), line(BETA), line(gamma))
    cs = build(
        read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)], {("A1", D1): p}
    )
    assert [c.change_type for c in cs.changes] == ["unchanged", "updated", "removed"]
    updated = cs.changes[1]
    assert updated.changed_fields == ["quantity", "market_value"]
    assert updated.old_values is not None and updated.old_values["quantity"] == "10"
    assert updated.new_values is not None and updated.new_values["quantity"] == "12"
    removed = cs.changes[2]
    assert (removed.row, removed.target_id, removed.new_values) == (
        None,
        p.lines[str(gamma.id)].id,
        None,
    )
    (w304,) = [i for i in cs.issues if i.code == "W-304"]
    assert w304.message == (
        "A1: Gamma Ltd was in the 01-Dec-2026 snapshot and is not in this file "
        "(will be shown as sold)."
    )


def test_differences_below_the_databases_precision_are_not_changes(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", market_value=Decimal("1200.00004"))

    p = prior(D1, line(ALPHA))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    assert kinds(cs) == [("unchanged", "Equity")]


def test_a_zero_quantity_is_a_removal_when_held_and_nothing_when_not(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", quantity=0, market_value=0, invested=0)
        equity(wb, 3, "Beta Ltd", quantity=0, market_value=0, invested=0)

    p = prior(D1, line(ALPHA))
    cs = build(
        read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)], {("A1", D1): p}
    )
    assert [c.change_type for c in cs.changes] == ["removed"]
    assert cs.changes[0].row == 2 and cs.changes[0].new_values is not None
    assert "W-304" not in codes(cs)  # it is in the file, with nothing left
    assert cs.batches[0].value_after == 0


def test_a_closed_row_that_is_not_matched_needs_no_decision(blank: bytes) -> None:
    """It may be a held share written another way: that one is not in the file, so it is removed."""

    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alfa Limited", quantity=0, market_value=0, invested=0)
        equity(wb, 3, "Beta Ltd")

    p = prior(D1, line(ALPHA), line(BETA))
    cs = build(
        read(blank, change), [hit("Equity", 2, None), hit("Equity", 3, BETA)], {("A1", D1): p}
    )
    assert sorted(c.change_type for c in cs.changes) == ["removed", "unchanged"]
    assert cs.closed == {("Equity", 2)}


def test_an_earlier_snapshot_is_the_one_compared_with(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", market_value=2000)

    p = prior(D0, line(ALPHA, market_value=Decimal(1000)))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    assert kinds(cs) == [("updated", "Equity")]
    assert cs.batches[0].value_before == Decimal(1000)
    w303 = next(i for i in cs.issues if i.code == "W-303")
    assert w303.message == "Equity row 2: Alpha Ltd value changed by 100.0% since 01-Nov-2026."


def test_rows_with_a_bad_cell_are_counted_and_left_out(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")
        equity(wb, 3, "Beta Ltd", quantity="ten")

    result = read(blank, change)
    assert result.failed_cells
    cs = build(result, [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)])
    (batch,) = cs.batches
    assert (batch.rows_parsed, batch.rows_failed, len(cs.changes)) == (2, 1, 1)


# --- checks ----------------------------------------------------------------------------------


def test_w301_quantity_times_price_against_value(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", price=100)  # 10 x 100 = 1000 against 1200
        equity(wb, 3, "Beta Ltd", price=Decimal("120.5"))  # 1205 against 1200: within 1%

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)])
    (w,) = [i for i in cs.issues if i.code == "W-301"]
    assert (w.row, w.message) == (
        2,
        "Equity row 2: Qty × Price = 1,000.00 differs from Current Value 1,200.00 by 16.7%.",  # noqa: RUF001
    )  # fmt: skip


def test_w303_and_w305_value_moves(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", market_value=1500)  # +25%
        equity(wb, 3, "Beta Ltd", market_value=120_000_000)  # 100,000 x: lakh

    p = prior(D1, line(ALPHA), line(BETA))
    cs = build(
        read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)], {("A1", D1): p}
    )
    assert [(i.code, i.row) for i in cs.issues if i.code in ("W-303", "W-305")] == [
        ("W-303", 2),
        ("W-305", 3),
    ]  # a lakh slip is not also called a move
    assert next(i for i in cs.issues if i.code == "W-305").message == (
        "Equity row 3: value looks like it was entered in lakh."
    )


def test_w305_catches_a_value_entered_100000_times_too_small(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", market_value=Decimal("0.012"))

    p = prior(D1, line(ALPHA, market_value=Decimal(1200)))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    assert "W-305" in codes(cs) and "W-303" not in codes(cs)


def test_w307_account_total_move(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", market_value=1500)

    p = prior(D1, line(ALPHA, market_value=Decimal(1000)))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    assert "Account A1: total value changed by 50.0%." in [i.message for i in cs.issues]
    tight = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p},
                  Tolerances(account_move_pct=Decimal(60)))  # fmt: skip
    assert "W-307" not in codes(tight)


def test_w306_invested_zero_on_a_listed_line(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", invested=0)
        equity(wb, 3, "Beta Ltd", invested=0, is_listed="N")

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)])
    assert [(i.code, i.row) for i in cs.issues] == [("W-306", 2)]


def test_i401_invested_is_worked_out_and_noted_once_per_sheet(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        for row, name in ((2, "Alpha Ltd"), (3, "Beta Ltd")):
            put(wb, "Equity", row, account_code="A1", as_of_date=D1, instrument_name=name,
                is_listed="Y", quantity=10, avg_cost=50, market_value=600)  # fmt: skip

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)])
    assert cs.batches[0].invested_after == Decimal(1000)  # 2 x 10 x 50
    (i,) = [i for i in cs.issues if i.code == "I-401"]
    assert (i.level, i.message) == (
        "info",
        "Equity: Invested was worked out as Qty × Avg Cost on 2 rows.",  # noqa: RUF001
    )  # fmt: skip


def test_w308_overlap_and_w309_average_cost(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1")
        account(wb, 3, "A2")
        equity(wb, 2, "Alpha Ltd", avg_cost=100, invested=1000)
        equity(wb, 3, "Alpha Ltd", account_code="A2", avg_cost=120, invested=1200)

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, ALPHA)])
    messages = {i.code: i.message for i in cs.issues}
    assert messages["W-308"] == "Alpha Ltd is held in A1 and A2. Overlap is tracked."
    assert (
        messages["W-309"] == "Alpha Ltd: average cost differs between A1 (100.00) and A2 (120.00)."
    )
    assert len(cs.batches) == 2


def test_w302_pms_tie_out(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", market_value=500_000)
        put(wb, "Cash & Others", 2, account_code="A1", as_of_date=D1, instrument_name="Cash",
            cash_type="cash", invested=100_000, market_value=100_000, currency="INR")  # fmt: skip
        put(wb, "PMS Summary", 2, account_code="A1", as_of_date=D1, total_value=650_000)

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)])
    (w,) = [i for i in cs.issues if i.code == "W-302"]
    assert w.message == (
        "Account A1: holdings total 600,000.00 differs from PMS Summary 650,000.00 by 50,000.00. "
        "Check for double counting or missing cash lines."
    )
    close = build(read(blank, change), [hit("Equity", 2, ALPHA)],
                  tol=Tolerances(pms_pct=Decimal(10)))  # fmt: skip
    assert "W-302" not in codes(close)  # within 10%


def test_the_tolerances_default_to_the_plans_values() -> None:
    t = Tolerances()
    assert (t.qty_price_pct, t.pms_pct, t.pms_abs_inr, t.value_move_pct, t.account_move_pct) == (
        Decimal(1), Decimal("0.5"), Decimal(1000), Decimal(20), Decimal(30),
    )  # fmt: skip


# --- what the review found -------------------------------------------------------------------


def test_nothing_is_called_removed_while_a_row_is_not_matched(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")
        equity(wb, 3, "Betta Limited")  # really Beta Ltd, but the matcher could not place it

    p = prior(D1, line(ALPHA), line(BETA))
    cs = build(
        read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, None)], {("A1", D1): p}
    )
    assert [c.change_type for c in cs.changes] == ["unchanged", "added"]
    assert "W-304" not in codes(cs)


def test_a_row_that_could_not_be_read_is_not_a_sale(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")
        equity(wb, 3, "Beta Ltd", quantity="ten")

    p = prior(D1, line(ALPHA), line(BETA), value=100)
    cs = build(
        read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)], {("A1", D1): p}
    )
    assert [c.change_type for c in cs.changes] == ["unchanged"]
    assert "W-304" not in codes(cs) and "W-307" not in codes(cs)  # the totals are incomplete


def test_w304_is_linked_to_the_removed_change(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")

    p = prior(D1, line(ALPHA), line(BETA))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    ((issue, removed),) = cs.links
    assert issue.code == "W-304" and removed.change_type == "removed"
    assert removed.natural_key == str(BETA.id)


def test_w314_counts_non_advised_lines_of_an_advised_account(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", is_advised="N")
        equity(wb, 3, "Beta Ltd")  # blank: as the account

    matches = [hit("Equity", 2, ALPHA), hit("Equity", 3, BETA)]
    result = read(blank, change)
    (w,) = [i for i in build(result, matches).issues if i.code == "W-314"]
    assert (w.level, w.message) == ("warning", "1 non-advised line in advised account A1.")
    not_advised = {"A1": AccountInfo(None, "H1", False)}
    assert "W-314" not in codes(build_change_set(result, matches, not_advised, {}))


def test_a_closed_position_is_not_an_overlap(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        holder(wb, 2)
        account(wb, 2, "A1")
        account(wb, 3, "A2")
        equity(wb, 2, "Alpha Ltd", quantity=0, market_value=0, invested=0)
        equity(wb, 3, "Alpha Ltd", account_code="A2", avg_cost=120)

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA), hit("Equity", 3, ALPHA)])
    assert "W-308" not in codes(cs) and "W-309" not in codes(cs)


def test_an_unknown_advised_flag_is_not_a_change(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")

    p = prior(D1, line(ALPHA))
    cs = build_change_set(read(blank, change), [hit("Equity", 2, ALPHA)], {}, {("A1", D1): p})
    assert kinds(cs) == [("unchanged", "Equity")]


def test_cash_amounts_are_rupees_whatever_the_currency_column_says(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        put(wb, "Cash & Others", 2, account_code="A1", as_of_date=D1, instrument_name="USD cash",
            cash_type="cash", invested=100, market_value=100, currency="USD")  # fmt: skip
        put(wb, "Cash & Others", 3, account_code="A1", as_of_date=D1, instrument_name="Cash",
            cash_type="cash", invested=50, market_value=50, currency="INR")  # fmt: skip

    cs = build(read(blank, change), [hit("Cash & Others", 2, None), hit("Cash & Others", 3, None)])
    # the Cash & Others amounts are rupee columns, so the totals add them as they are
    assert cs.batches[0].value_after == Decimal(150)


def test_a_value_too_big_for_the_database_does_not_stop_the_build(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", quantity=Decimal("1E+25"))

    p = prior(D1, line(ALPHA))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    assert kinds(cs) == [("updated", "Equity")]


def test_a_total_with_no_amounts_to_add_up_is_unknown_not_zero(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd", invested=None, market_value=None)

    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)])
    batch = cs.batches[0]
    assert (batch.invested_after, batch.value_after) == (None, None)


def test_a_removed_line_carries_the_instruments_name(blank: bytes) -> None:
    def change(wb: Workbook) -> None:
        base(wb)
        equity(wb, 2, "Alpha Ltd")

    p = prior(D1, line(ALPHA), line(BETA))
    cs = build(read(blank, change), [hit("Equity", 2, ALPHA)], {("A1", D1): p})
    removed = next(c for c in cs.changes if c.change_type == "removed")
    assert removed.old_values is not None and removed.old_values["instrument_name"] == "Beta Ltd"


def test_the_sheet_of_a_line_does_not_depend_on_the_order_of_stored_json() -> None:
    from types import SimpleNamespace

    from app.services.template_holdings import _sheet_of
    from app.template.spec import canonical_json, parse_spec

    from_file = loader("IB-T1.0").spec
    stored = parse_spec(canonical_json(from_file.model_dump())).spec  # keys sorted, as from JSONB
    assert list(stored.sheet_asset_classes) != list(from_file.sheet_asset_classes)
    portal_line: Any = SimpleNamespace(source_sheet=None, currency="INR")
    for value in from_file.lists["asset_classes"].values:
        expected = next(
            (n for n, classes in from_file.sheet_asset_classes.items() if value.value in classes),
            "Cash & Others",
        )
        assert _sheet_of(stored, {}, portal_line, value.value) == expected


def test_a_date_in_an_extra_column_is_compared_and_can_be_stored(blank: bytes) -> None:
    import json

    day = date(2025, 3, 4)

    def compared(stored: str) -> Any:
        def change(wb: Workbook) -> None:
            base(wb)
            put(wb, "Global & Offshore", 2, account_code="A1", as_of_date=D1,
                instrument_name="Alpha Ltd", global_type="us_equity", quantity=10, invested=1000,
                market_value=1200, currency="USD", fx_rate=80, subscription_date=day)  # fmt: skip

        old = dataclasses.replace(
            line(ALPHA, currency="USD", fx_rate=Decimal(80)),
            sheet="Global & Offshore", extra={"subscription_date": stored},
        )  # fmt: skip
        cs = build(
            read(blank, change), [hit("Global & Offshore", 2, ALPHA)], {("A1", D1): prior(D1, old)}
        )
        (found,) = cs.changes
        json.dumps([found.old_values, found.new_values])
        return found

    assert compared("2025-03-04").change_type == "unchanged"
    changed = compared("2025-03-01")
    assert changed.changed_fields == ["subscription_date"]
    assert changed.new_values["subscription_date"] == "2025-03-04"


def test_versions_are_not_different_because_a_number_is_written_another_way() -> None:
    from app.services.snapshots import _same

    assert _same("12.500", "12.5") and _same("22.333333333333332", "22.33333333333333")
    assert _same(None, None) and _same(Decimal("1.0"), Decimal(1))
    for x, y in [("12.5", "12.6"), ("007", "7"), (None, "1.5"), ("a.b", "a.c"), (True, False)]:
        assert not _same(x, y)


@pytest.mark.parametrize(
    ("key", "stored", "same", "other"),
    [
        ("notes", "Call first", "Call first", "Call later"),
        ("source_text", "Broker 30-Nov", "Broker 30-Nov", "Broker 31-Dec"),
        ("realised_pnl_reported", Decimal("1234.5679"), 1234.56789, 1300),
    ],
)
def test_an_edit_to_only_a_note_the_source_or_the_realised_pnl_is_an_update(
    blank: bytes, key: str, stored: Any, same: Any, other: Any
) -> None:
    def compared(typed: Any) -> Any:
        def change(wb: Workbook) -> None:
            base(wb)
            put(wb, "ETFs", 2, account_code="A1", as_of_date=D1, instrument_name="Alpha Ltd",
                quantity=10, invested=1000, market_value=1200, **{key: typed})  # fmt: skip

        old = dataclasses.replace(line(ALPHA), sheet="ETFs", extra={key: stored})
        cs = build(read(blank, change), [hit("ETFs", 2, ALPHA)], {("A1", D1): prior(D1, old)})
        (found,) = cs.changes
        return found

    assert compared(same).change_type == "unchanged"  # money is kept to 4 decimals
    edited = compared(other)
    assert edited.changed_fields == [key]
    json.dumps([edited.old_values, edited.new_values])  # both are stored as JSON
    assert compared(None).changed_fields == [key]  # cleared


def test_a_sector_that_means_none_is_not_kept_and_large_amounts_name_the_row() -> None:
    assert sector_of("Equity", 2, {"sector": " Banks "}) == "Banks"
    assert [sector_of("Equity", 2, {"sector": x}) for x in ("-", "NA", "", None)] == [None] * 4
    with pytest.raises(CommitError, match="Equity row 7: the sector is too long"):
        sector_of("Equity", 7, {"sector": "x" * 301})
    with pytest.raises(CommitError, match="ETFs row 3: the realised pnl is too large"):
        line_fields("ETFs", 3, {"realised_pnl_reported": Decimal(10**16)}, True)
