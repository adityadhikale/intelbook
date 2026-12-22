"""The valuation and consolidation arithmetic, without a database (PLAN.md §12)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.analytics import aggregate as agg
from app.analytics import valuation as val

H, A1, A2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def _line(
    account: uuid.UUID,
    inst: uuid.UUID,
    value: str,
    invested: str | None,
    cost: str | None = None,
    advised: bool = True,
    asset: str = "equity",
    sector: str | None = None,
) -> val.Line:
    return val.Line(account, H, None, inst, f"I-{str(inst)[:4]}", None, asset, sector, "INR",
                    Decimal(1), Decimal(cost) if cost else None,
                    Decimal(invested) if invested is not None else None, Decimal(value), advised,
    )  # fmt: skip


def test_totals_use_only_costed_lines_for_the_return() -> None:
    i = uuid.uuid4()
    t = val.totals([_line(A1, i, "1200", "1000"), _line(A1, uuid.uuid4(), "500", None)])
    assert (t.value, t.invested, t.pnl, t.lines, t.lines_without_cost) == (
        Decimal(1700), Decimal(1000), Decimal(200), 2, 1,
    )  # fmt: skip
    assert t.return_on_cost == Decimal(20)


def test_no_cost_means_no_return_and_payables_reduce_the_total() -> None:
    t = val.totals(
        [
            _line(A1, uuid.uuid4(), "-300", None, asset="payable"),
            _line(A1, uuid.uuid4(), "1000", None),
        ]
    )
    assert t.value == Decimal(700) and t.return_on_cost is None
    assert val.totals([]).value == 0


def test_stale_after_35_days() -> None:
    from datetime import date

    assert not val.is_stale(date(2026, 1, 1), date(2026, 2, 5))  # 35 days
    assert val.is_stale(date(2026, 1, 1), date(2026, 2, 6))  # 36 days


def test_consolidation_overlap_cost_and_concentration() -> None:
    x, y = uuid.uuid4(), uuid.uuid4()
    lines = [
        _line(A1, x, "600", "500", "100", sector="IT"),
        _line(A2, x, "400", "400", "110", sector="IT"),
        _line(A1, y, "1000", "900", "50", asset="mutual_fund"),
        _line(A1, uuid.uuid4(), "-200", None, asset="payable"),
    ]
    pos = agg.consolidate(lines)
    assert [p.value for p in pos] == [Decimal(1000), Decimal(1000), Decimal(-200)]
    both = [p for p in pos if p.accounts == 2]
    assert len(both) == 1 and agg.cost_differs(both[0]) == [H]
    assert [p.instrument_id for p in agg.overlaps(pos)] == [x]
    assert agg.share(Decimal(250), Decimal(1000)) == Decimal(25)
    assert agg.share(Decimal(1), Decimal(0)) is None
    assert agg.sector_weights(pos) == [("IT", Decimal(1000)), (agg.UNCLASSIFIED, Decimal(1000))]


def test_cash_and_payables_are_no_overlap_and_no_concentration() -> None:
    bank = uuid.uuid4()
    lines = [
        _line(A1, bank, "500", "500", "1", asset="cash"),
        _line(A2, bank, "500", "500", "2", asset="cash"),
    ]
    pos = agg.consolidate(lines)
    assert pos[0].accounts == 2 and agg.overlaps(pos) == [] and agg.cost_differs(pos[0]) == []
    assert agg.sector_weights(pos) == []


def test_cost_differs_compares_each_account_by_weighted_cost_with_a_tolerance() -> None:
    x = uuid.uuid4()
    # Account 1 holds two lots (10 and 12, equal quantity) = 11 on average; account 2 holds 11.
    same = agg.consolidate([
        _line(A1, x, "100", "100", "10"), _line(A1, x, "100", "100", "12"),
        _line(A2, x, "100", "100", "11"),
    ])  # fmt: skip
    assert agg.cost_differs(same[0]) == []
    rounding = agg.consolidate([
        _line(A1, x, "100", "100", "100.12"), _line(A2, x, "100", "100", "100.1200003"),
    ])  # fmt: skip
    assert agg.cost_differs(rounding[0]) == []
    apart = agg.consolidate([_line(A1, x, "1", "1", "100"), _line(A2, x, "1", "1", "101")])
    assert agg.cost_differs(apart[0]) == [H]


def test_a_negative_cost_basis_gives_no_return() -> None:
    t = val.totals([_line(A1, uuid.uuid4(), "-50", "-100", asset="payable")])
    assert t.return_on_cost is None
