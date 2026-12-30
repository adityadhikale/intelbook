"""Plan against actual and concentration (PLAN.md M7, screen 8). Pure tests, synthetic data."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from app.analytics import aggregate as agg
from app.analytics.plan_actual import Comparison, Target, compare
from app.analytics.valuation import Line

DAY = date(2026, 12, 30)
A1, A2, H1, H2, PMS = (uuid.uuid4() for _ in range(5))
PRODUCTS = {A1: PMS}


def held(value: int, invested: int | None, **more: Any) -> Line:
    values: dict[str, Any] = {
        "account_id": A1, "holder_id": H1, "sleeve": None, "instrument_id": uuid.uuid4(),
        "instrument_name": "Alpha", "isin": None, "asset_class": "equity", "sector": None,
        "currency": "INR", "quantity": Decimal(1), "avg_cost": None, "advised": True, **more,
    }  # fmt: skip
    cost = None if invested is None else Decimal(invested)
    return Line(value=Decimal(value), invested=cost, **values)


def target(amount: int | None = None, **more: Any) -> Target:
    values: dict[str, Any] = {
        "product_id": PMS, "asset_class": None, "holder_id": None, "account_id": None,
        "pct": None, "line_type": "new_money", "deploy_by": None, "status": "planned", **more,
    }  # fmt: skip
    if values["asset_class"]:
        values["product_id"] = None
    return Target(id=uuid.uuid4(), amount=None if amount is None else Decimal(amount), **values)


def run(targets: list[Target], now: list[Line], before: list[Line], **more: Any) -> Comparison:
    return compare(targets, now, before, PRODUCTS, DAY, **more)


def test_new_money_is_the_rise_in_cost_and_the_other_types_are_the_value_held() -> None:
    before, now = [held(900, 1000)], [held(1500, 1400)]
    for kind, basis, actual, state in (
        ("new_money", "added", 400, "partly"), ("switch", "added", 400, "partly"),
        ("rebalance", "held", 1500, "over"), ("hold", "held", 1500, "over"),
        (None, "held", 1500, "over"),
    ):  # fmt: skip
        (r,) = run([target(1000, line_type=kind)], now, before).results
        assert (r.basis, r.actual, r.state) == (basis, Decimal(actual), state), kind
    # A rise in price is not money put in.
    (r,) = run([target(1000)], [held(5000, 1000)], before).results
    assert (r.actual, r.state) == (Decimal(0), "not_started")
    # Within 1% of the amount is reached; more than asked for is not a problem for new money.
    for cost, state in ((1989, "partly"), (1990, "reached"), (9000, "reached")):
        (r,) = run([target(1000)], [held(1, cost)], before).results
        assert r.state == state, cost


def test_only_the_exchange_rate_is_not_new_money() -> None:
    same = uuid.uuid4()

    def fund(native: int, rate: int, key: uuid.UUID = same) -> Line:
        return held(native * rate, native * rate, currency="USD", instrument_id=key,
                    invested_native=Decimal(native), fx_rate=Decimal(rate))  # fmt: skip

    (r,) = run([target(1000)], [fund(100, 90)], [fund(100, 80)]).results
    assert (r.actual, r.state) == (Decimal(0), "not_started")
    (r,) = run([target(1000)], [fund(110, 90)], [fund(100, 80)]).results
    assert r.actual == Decimal(900)  # ten more dollars at today's rate


def test_an_unknown_cost_gives_no_figure_but_cash_counts_at_its_value() -> None:
    (r,) = run([target(1000)], [held(10, None)], []).results
    assert (r.actual, r.state, r.cost_unknown) == (None, "unknown", True)
    (r,) = run([target(1000, line_type="hold")], [held(1000, None)], []).results
    assert (r.state, r.cost_unknown) == ("reached", False)
    # Cash that was already there and is now a share: nothing was added.
    cash = held(500, None, asset_class="cash")
    (r,) = run([target(1000)], [held(480, 500)], [cash]).results
    assert r.actual == Decimal(0)


def test_a_target_share_is_of_the_whole_advised_value() -> None:
    now = [held(300, 300), held(700, 700, account_id=A2, asset_class="bond")]
    found = run([target(pct=Decimal(30)), target(pct=Decimal(80), asset_class="bond"),
                 target(pct=Decimal(60), asset_class="bond"),
                 target(pct=Decimal(5), asset_class="aif")], now, [])  # fmt: skip
    assert [r.state for r in found.results] == ["reached", "partly", "not_started", "not_started"]
    # The two bond lines share the 70%: the first one is filled first.
    assert [r.actual_pct for r in found.results[1:3]] == [Decimal(70), Decimal(0)]
    assert found.results[1].shared_scope
    (r,) = run([target(1000, pct=Decimal(99), line_type="hold", asset_class="bond",
                       holder_id=H2)], now, []).results  # fmt: skip
    assert (r.actual, r.actual_pct, r.state) == (Decimal(0), Decimal(0), "not_started")


def test_lines_for_the_same_thing_do_not_count_the_same_money_twice() -> None:
    first = target(600, deploy_by=date(2026, 12, 1))
    late = target(600)
    dropped = target(600, status="dropped")
    found = run([late, first, dropped], [held(1000, 1000)], [])
    by_id = {r.id: r for r in found.results}
    assert (by_id[first.id].actual, by_id[first.id].state) == (Decimal(600), "reached")
    assert (by_id[late.id].actual, by_id[late.id].state) == (Decimal(400), "partly")
    assert by_id[late.id].shared_scope and by_id[dropped.id].state == "dropped"
    assert by_id[dropped.id].actual is None
    # A line marked deployed comes first, with or without a date.
    done, waiting = target(600, status="deployed"), target(600, deploy_by=date(2026, 12, 1))
    found = run([waiting, done], [held(600, 600)], [])
    assert [r.actual for r in found.results] == [Decimal(0), Decimal(600)]


def test_a_switch_inside_one_account_counts_in_the_new_product() -> None:
    line, same = target(1000, line_type="switch"), [held(1000, 1000)]
    moved = compare([line], same, same, {A1: PMS}, DAY, products_before={A1: uuid.uuid4()})
    assert (moved.results[0].actual, moved.results[0].state) == (Decimal(1000), "reached")
    stayed = compare([line], same, same, {A1: PMS}, DAY)
    assert (stayed.results[0].actual, stayed.results[0].state) == (Decimal(0), "not_started")


def test_overdue_overlap_late_accounts_and_what_no_line_covers() -> None:
    now = [held(100, 100), held(50, 50, account_id=A2, asset_class="bond")]
    past = date(2026, 12, 10)
    lines = [target(1000, deploy_by=past), target(1000, deploy_by=DAY),
             target(1000, deploy_by=past, status="deployed"),
             target(10, asset_class="equity", deploy_by=past)]  # fmt: skip
    found = run(lines, now, [], late=[A1])
    assert [r.overdue for r in found.results] == [True, False, False, False]
    assert all(r.overlaps for r in found.results)  # the equity line and the product's lines
    assert found.results[0].late_accounts == (A1,)
    assert (found.total, found.not_covered) == (Decimal(150), Decimal(50))
    # A plan with nothing left to do covers nothing.
    assert run([target(1, status="dropped")], now, []).not_covered == Decimal(150)
    nothing = run([target(1000), target(pct=Decimal(5))], [], [])
    assert [r.state for r in nothing.results] == ["not_started", "unknown"]


def test_fund_houses_are_joined_and_limits_warn_only_about_what_is_known() -> None:
    def fund(value: int, house: str | None, kind: str = "mutual_fund") -> Line:
        return held(value, value, asset_class=kind, fund_house=house)

    lines = [fund(300, "Test  Mutual Fund"), fund(200, "test mutual fund", "etf"),
             fund(250, None), held(150, 150, sector="Banks"), held(100, 100),
             held(900, 900, asset_class="cash")]  # fmt: skip
    positions = agg.consolidate(lines)
    found = agg.concentration(positions, agg.Limits())
    assert found.gross == Decimal(1000) and found.breaches == []  # zero is no limit
    assert found.houses == [("Test  Mutual Fund".replace("  ", " "), Decimal(500)),
                            (agg.NO_HOUSE, Decimal(250))]  # fmt: skip
    assert found.funds_without_house == 1
    tight = agg.concentration(positions, agg.Limits(Decimal(12), Decimal(10), Decimal(20)))
    assert [(b.kind, b.name, b.share) for b in tight.breaches] == [
        ("stock", "Alpha", Decimal(15)), ("sector", "Banks", Decimal(15)),
        ("fund_house", "Test Mutual Fund", Decimal(50)),
    ]  # fmt: skip
    # At the limit is not above it.
    at = agg.concentration(positions, agg.Limits(Decimal(15), Decimal(15), Decimal(50)))
    assert at.breaches == []
