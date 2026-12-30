"""Plan against actual (PLAN.md M7): what each line of an allocation plan asked for and what the
advised holdings show.

A line names a product or an asset class, and may be narrowed to one holder or account. Its
amount is read by its type:

- New money and Switch: money to be ADDED. Measured by the rise in the cost of the holdings
  since the plan date, without the part that only the exchange rate added.
- Rebalance, Hold or no type: the TOTAL to be held. Measured by today's value.

A target % is always a share of the client's advised value. Where a line has both, the amount
decides its state. Percentages are percentage points.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Literal

from app.analytics.aggregate import BALANCE_CLASSES
from app.analytics.combined import add_cost, restated
from app.analytics.valuation import HUNDRED, ZERO, Line

ADDED_TYPES = ("new_money", "switch")
AMOUNT_TOLERANCE = Decimal("0.01")  # of the target
SMALLEST = Decimal(1)  # one rupee, so a target of zero can be reached
PCT_TOLERANCE = Decimal("0.5")

State = Literal["dropped", "not_started", "partly", "reached", "over", "unknown"]
Basis = Literal["added", "held"]


@dataclass(frozen=True)
class Target:
    """One line of the plan."""

    id: uuid.UUID
    product_id: uuid.UUID | None
    asset_class: str | None
    holder_id: uuid.UUID | None
    account_id: uuid.UUID | None
    amount: Decimal | None
    pct: Decimal | None
    line_type: str | None
    deploy_by: date | None
    status: str

    @property
    def basis(self) -> Basis:
        return "added" if self.line_type in ADDED_TYPES else "held"

    @property
    def scope(self) -> tuple[object, ...]:
        return (self.product_id, self.asset_class, self.holder_id, self.account_id)

    def covers(self, line: Line, products: Mapping[uuid.UUID, uuid.UUID]) -> bool:
        if self.product_id is not None:
            if products.get(line.account_id) != self.product_id:
                return False
        elif line.asset_class != self.asset_class:
            return False
        return self.holder_id in (None, line.holder_id) and self.account_id in (
            None,
            line.account_id,
        )


@dataclass(frozen=True)
class Result:
    id: uuid.UUID
    basis: Basis
    state: State
    overdue: bool
    value: Decimal  # held now in the line's scope
    share: Decimal | None  # of the advised value
    actual: Decimal | None  # what counts towards the target amount; None: unknown, or no amount
    actual_pct: Decimal | None  # what counts towards the target %
    cost_unknown: bool = False
    overlaps: bool = False  # some of the same holdings count in another line too
    shared_scope: bool = False  # filled together with other lines for exactly the same thing
    late_accounts: tuple[uuid.UUID, ...] = ()  # first holdings after the plan date


@dataclass(frozen=True)
class Comparison:
    results: list[Result]
    total: Decimal  # the advised value now
    not_covered: Decimal  # the value that no line of the plan is about


def _cost(lines: Sequence[Line]) -> Decimal | None:
    """None when a holding has no cost: the rise would then be wrong. Cash and payables without
    one count at their value, so buying a share with cash already there adds nothing."""
    total = ZERO
    for line in lines:
        cost = line.invested
        if cost is None and line.asset_class in BALANCE_CLASSES:
            cost = line.value
        if cost is None:
            return None
        total += cost
    return total


def _rate_only(before: Sequence[Line], now: Sequence[Line]) -> Decimal:
    """The part of the change in rupee cost that only the exchange rate made, by account."""
    held: list[dict[uuid.UUID, dict[uuid.UUID, tuple[Decimal, Decimal]]]] = [{}, {}]
    for side, lines in zip(held, (before, now), strict=True):
        for x in lines:
            if x.currency != "INR" and x.invested_native is not None and x.fx_rate is not None:
                of_account = side.setdefault(x.account_id, {})
                add_cost(of_account, x.instrument_id, x.invested_native, x.fx_rate)
    return sum((restated(held[0].get(key, {}), new) for key, new in held[1].items()), ZERO)


def state_of(basis: Basis, target: Decimal, actual: Decimal | None, tolerance: Decimal) -> State:
    if actual is None:
        return "unknown"
    if basis == "held" and actual > target + tolerance:
        return "over"
    if actual >= target - tolerance:
        return "reached"
    return "not_started" if actual <= tolerance else "partly"


def _fill(
    group: Sequence[tuple[uuid.UUID, Decimal, bool, date | None]], actual: Decimal
) -> dict[uuid.UUID, Decimal]:
    """Lines for exactly the same thing are filled one after the other: those marked deployed,
    then the earliest deploy-by date first, so that no rupee counts twice. What is over goes to
    the last one."""
    order = sorted(group, key=lambda x: (not x[2], x[3] is None, x[3] or date.max))
    out: dict[uuid.UUID, Decimal] = {}
    left = actual
    for n, (key, target, _, _) in enumerate(order):
        given = left if n == len(order) - 1 else min(max(left, ZERO), target)
        out[key] = given
        left -= given
    return out


def compare(
    targets: Sequence[Target],
    now: Sequence[Line],
    before: Sequence[Line],
    products: Mapping[uuid.UUID, uuid.UUID],
    day: date,
    late: Collection[uuid.UUID] = (),
    products_before: Mapping[uuid.UUID, uuid.UUID] | None = None,
) -> Comparison:
    """`now` and `before` are the advised holding lines on the day and on the plan date;
    `products` says which product an account is in on the day, `products_before` on the plan date
    (the same when left out); `late` are accounts whose first holdings
    are dated after the plan date."""
    total = sum((x.value for x in now), ZERO)
    live = [t for t in targets if t.status != "dropped"]
    mine = {t.id: [x for x in now if t.covers(x, products)] for t in targets}
    then = products if products_before is None else products_before
    was = {t.id: [x for x in before if t.covers(x, then)] for t in targets}

    # What each live line has towards its amount and its %, before lines share it.
    amounts: dict[uuid.UUID, Decimal | None] = {}
    shares: dict[uuid.UUID, Decimal | None] = {}
    groups: dict[tuple[object, ...], list[Target]] = {}
    for t in live:
        value = sum((x.value for x in mine[t.id]), ZERO)
        if t.amount is not None:
            if t.basis == "held":
                amounts[t.id] = value
            else:
                paid, paid_before = _cost(mine[t.id]), _cost(was[t.id])
                amounts[t.id] = (
                    None
                    if paid is None or paid_before is None
                    else paid - paid_before - _rate_only(was[t.id], mine[t.id])
                )
            groups.setdefault(("amount", t.basis, *t.scope), []).append(t)
        if t.pct is not None:
            shares[t.id] = None if total <= 0 else value / total * HUNDRED
            groups.setdefault(("pct", *t.scope), []).append(t)
    together: set[uuid.UUID] = set()
    for key, group in groups.items():
        if len(group) < 2:
            continue
        together |= {t.id for t in group}
        of = amounts if key[0] == "amount" else shares
        whole = of[group[0].id]
        if whole is not None:
            wanted = [
                (
                    t.id,
                    (t.amount if key[0] == "amount" else t.pct) or ZERO,
                    t.status == "deployed",
                    t.deploy_by,
                )
                for t in group
            ]
            of.update(_fill(wanted, whole))

    overlapping: set[uuid.UUID] = set()
    for i, a in enumerate(live):
        for b in live[i + 1 :]:
            if a.scope != b.scope and any(b.covers(x, products) for x in mine[a.id]):
                overlapping |= {a.id, b.id}

    results = []
    for t in targets:
        value = sum((x.value for x in mine[t.id]), ZERO)
        result = Result(
            t.id, t.basis, "dropped", False, value,
            None if total <= 0 else value / total * HUNDRED, None, None,
        )  # fmt: skip
        if t.status != "dropped":
            actual, pct = amounts.get(t.id), shares.get(t.id)
            if t.amount is not None:
                tolerance = max(t.amount * AMOUNT_TOLERANCE, SMALLEST)
                state = state_of(t.basis, t.amount, actual, tolerance)
            else:
                state = state_of("held", t.pct or ZERO, pct, PCT_TOLERANCE)
            result = replace(
                result,
                state=state,
                overdue=t.deploy_by is not None
                and t.deploy_by < day
                and t.status != "deployed"
                and state in ("not_started", "partly"),
                actual=actual,
                actual_pct=pct,
                cost_unknown=t.amount is not None and actual is None,
                overlaps=t.id in overlapping,
                shared_scope=t.id in together,
                late_accounts=tuple(sorted({x.account_id for x in mine[t.id]} & set(late)))
                if t.basis == "added" and t.amount is not None
                else (),
            )
        results.append(result)
    not_covered = sum((x.value for x in now if not any(t.covers(x, products) for t in live)), ZERO)
    return Comparison(results, total, not_covered)
