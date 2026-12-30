"""Consolidated holdings: one row per instrument across accounts and holders, the overlap list
and the concentration measures (PLAN.md screen 8, rules W-308 and W-309)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from app.analytics.valuation import HUNDRED, ZERO, Line

TOP_N = 10
UNCLASSIFIED = "Unclassified"
NO_HOUSE = "No fund house recorded"
# Funds that a fund house runs: one of these without a fund house is counted as missing.
FUND_CLASSES = ("mutual_fund", "etf")
# Asset classes that are single stocks, for the single-stock concentration.
STOCK_CLASSES = ("equity", "unlisted_equity", "us_equity")
# Cash and payables are one instrument per type shared by every account: they are not an
# overlap and not a concentration, so the overlap list and the concentration leave them out.
BALANCE_CLASSES = ("cash", "payable")
# Two average costs closer than this (in rupees) are the same cost.
COST_TOLERANCE = Decimal("0.005")


@dataclass
class Position:
    instrument_id: uuid.UUID
    name: str
    isin: str | None
    asset_class: str
    sector: str | None
    fund_house: str | None = None
    value: Decimal = ZERO
    quantity: Decimal = ZERO
    invested: Decimal = ZERO
    pnl: Decimal = ZERO
    costed_value: Decimal = ZERO
    lines: list[Line] = field(default_factory=list)

    @property
    def accounts(self) -> int:
        return len({line.account_id for line in self.lines})

    @property
    def lines_without_cost(self) -> int:
        return sum(1 for line in self.lines if line.invested is None)

    @property
    def return_on_cost(self) -> Decimal | None:
        return None if self.invested <= 0 else self.pnl / self.invested * HUNDRED


def consolidate(lines: list[Line]) -> list[Position]:
    """Positions largest first (ties by name, so the order is stable)."""
    by_instrument: dict[uuid.UUID, Position] = {}
    for line in lines:
        pos = by_instrument.get(line.instrument_id)
        if pos is None:
            pos = by_instrument[line.instrument_id] = Position(
                line.instrument_id, line.instrument_name, line.isin, line.asset_class,
                line.sector, line.fund_house,
            )  # fmt: skip
        pos.lines.append(line)
        pos.value += line.value
        pos.quantity += line.quantity
        if line.invested is not None:
            pos.invested += line.invested
            pos.pnl += line.value - line.invested
    return sorted(by_instrument.values(), key=lambda p: (-p.value, p.name.casefold()))


def overlaps(positions: list[Position]) -> list[Position]:
    """Instruments held in two or more accounts (W-308), leaving out cash and payables."""
    return [p for p in positions if p.accounts >= 2 and p.asset_class not in BALANCE_CLASSES]


def cost_differs(position: Position) -> list[uuid.UUID]:
    """Holders that hold this instrument in two accounts at different average costs (W-309)."""
    if position.asset_class in BALANCE_CLASSES:
        return []
    # Per holder and account: quantity-weighted average cost of its lines of this instrument.
    cost: dict[tuple[uuid.UUID, uuid.UUID], tuple[Decimal, Decimal]] = {}
    for line in position.lines:
        if line.avg_cost is None or line.quantity <= 0:
            continue
        key = (line.holder_id, line.account_id)
        total, qty = cost.get(key, (ZERO, ZERO))
        cost[key] = (total + line.avg_cost * line.quantity, qty + line.quantity)
    per_holder: dict[uuid.UUID, list[Decimal]] = {}
    for (holder, _), (total, qty) in cost.items():
        per_holder.setdefault(holder, []).append(total / qty)
    return [
        h
        for h, costs in per_holder.items()
        if len(costs) > 1 and max(costs) - min(costs) > COST_TOLERANCE
    ]


def share(part: Decimal, whole: Decimal) -> Decimal | None:
    """Percentage points of the whole; None when there is nothing to divide by."""
    return None if whole <= 0 else part / whole * HUNDRED


def sector_weights(positions: list[Position]) -> list[tuple[str, Decimal]]:
    out: dict[str, Decimal] = {}
    for pos in positions:
        if pos.value > 0 and pos.asset_class not in BALANCE_CLASSES:
            key = pos.sector or UNCLASSIFIED
            out[key] = out.get(key, ZERO) + pos.value
    return sorted(out.items(), key=lambda kv: (-kv[1], kv[0].casefold()))


def fund_house_weights(positions: list[Position]) -> list[tuple[str, Decimal]]:
    """The value per fund house, largest first. Names that differ only in case or spaces are
    one house; funds without one are together under `NO_HOUSE`."""
    out: dict[str, Decimal] = {}
    shown: dict[str, str] = {}
    for pos in positions:
        name = " ".join((pos.fund_house or "").split())
        if pos.value <= 0 or not (name or pos.asset_class in FUND_CLASSES):
            continue
        name = name or NO_HOUSE
        key = name.casefold()
        shown.setdefault(key, name)
        out[key] = out.get(key, ZERO) + pos.value
    return sorted(
        ((shown[key], value) for key, value in out.items()),
        key=lambda kv: (-kv[1], kv[0].casefold()),
    )


@dataclass(frozen=True)
class Limits:
    """The largest share one thing may have, in percentage points; zero: no limit."""

    stock: Decimal = ZERO
    sector: Decimal = ZERO
    fund_house: Decimal = ZERO


@dataclass(frozen=True)
class Breach:
    kind: str  # stock, sector or fund_house
    name: str
    share: Decimal
    limit: Decimal


@dataclass(frozen=True)
class Concentration:
    """Positions with a positive value, without cash and payables, and the shares of it."""

    held: list[Position]
    gross: Decimal
    sectors: list[tuple[str, Decimal]]
    houses: list[tuple[str, Decimal]]
    funds_without_house: int
    breaches: list[Breach]


def concentration(positions: list[Position], limits: Limits) -> Concentration:
    held = [p for p in positions if p.value > 0 and p.asset_class not in BALANCE_CLASSES]
    gross = sum((p.value for p in held), ZERO)
    sectors, houses = sector_weights(held), fund_house_weights(held)
    stocks = [(p.name, p.value) for p in held if p.asset_class in STOCK_CLASSES]
    breaches = []
    for kind, limit, rows in (
        ("stock", limits.stock, stocks),
        ("sector", limits.sector, sectors),
        ("fund_house", limits.fund_house, houses),
    ):
        for name, value in rows:
            part = share(value, gross)
            # What is not classified is not one sector or one house.
            known = name not in (UNCLASSIFIED, NO_HOUSE)
            if known and limit > 0 and part is not None and part > limit:
                breaches.append(Breach(kind, name, part, limit))
    missing = sum(1 for p in held if p.asset_class in FUND_CLASSES and not _named(p.fund_house))
    return Concentration(held, gross, sectors, houses, missing, breaches)


def _named(value: str | None) -> bool:
    return bool(value and value.strip())
