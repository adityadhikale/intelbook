"""A made-up report with every section, for the attribution check in CI (PLAN.md §22.9) and for
looking at the layout. No real person, account or holding."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.reports.content import (
    Column,
    Figure,
    Figures,
    Paragraph,
    Report,
    Section,
    Table,
    Value,
    disclaimer_section,
)

DAY = date(2026, 12, 31)
RUPEES = "(\u20b9)"


def _holdings(key: str, count: int) -> Section:
    rows: list[tuple[Value, ...]] = []
    cost = value = Decimal(0)
    for n in range(1, count + 1):
        invested, worth = Decimal(n * 125000), Decimal(n * 125000 + (n % 5 - 2) * 21500)
        cost, value = cost + invested, value + worth
        gain = worth - invested
        rows.append(
            (f"Sample Company {n} Limited\nINE{n:06d}010", "Equity", Decimal(n * 40),
             Decimal(3125), invested, worth, gain, gain / invested * 100)
        )  # fmt: skip
    return Section(
        key,
        [
            Table(
                columns=(
                    Column("Instrument", width=3.1), Column("Class", width=1.2),
                    Column("Quantity", "quantity", 1.3), Column("Average cost", "quantity", 1.3),
                    Column(f"Invested {RUPEES}", "money", 1.5),
                    Column(f"Value {RUPEES}", "money", 1.5),
                    Column(f"Gain {RUPEES}", "money", 1.4),
                    Column("Return on cost", "percent", 1.1),
                ),
                rows=rows,
                title="ACC-001 Main account",
                note="Sample Holder \u00b7 Sample Broker \u00b7 Demat \u00b7 holdings as of "
                "31-Dec-2026",
                total=("Total", None, None, None, cost, value, value - cost,
                       (value - cost) / cost * 100),
            )
        ],
    )  # fmt: skip


def sample() -> Report:
    money = (Column(f"Invested {RUPEES}", "money", 1.4), Column(f"Value {RUPEES}", "money", 1.4))
    split: list[tuple[Value, ...]] = [
        ("Equity", Decimal(24000000), Decimal(27150000), Decimal("64.21")),
        ("Mutual fund", Decimal(12000000), Decimal(13133500), Decimal("31.06")),
        ("Cash", Decimal(2000000), Decimal(2000000), Decimal("4.73")),
    ]
    note = Table(
        columns=(Column("Theme"), Column("What the data shows"), Column("Suggested direction")),
        rows=[("Concentration", "The five largest holdings are 48% of the value.",
               "Reduce them over two quarters.")],
        title="Review notes",
        blocks=True,
    )  # fmt: skip
    action = Table(
        columns=(Column("Action"), Column("Owner"), Column("Due", "date"), Column("Status")),
        rows=[("Reduce Sample Company 1", "CREST", DAY, "Not started")],
        blocks=True,
    )
    returns = Table(
        columns=(Column("Period", width=2.2), Column("From", "date", 1.2),
                 Column("To", "date", 1.2), Column("Before CREST fee", "percent", 1.3),
                 Column("After CREST fee", "percent", 1.3), Column("Benchmark", "percent", 1.2)),
        rows=[("1 year", date(2025, 12, 31), DAY, Decimal("14.20"), Decimal("13.05"),
               Decimal("11.90"))],
        title="Sample Family",
    )  # fmt: skip
    plan = Table(
        columns=(Column("Planned for", width=2), Column("Type", width=1.1),
                 Column("Deploy by", "date", 1.2), Column(f"Target {RUPEES}", "money", 1.4),
                 Column(f"So far {RUPEES}", "money", 1.4), Column("State", width=1.3)),
        rows=[("Sample Fund", "New money", DAY, Decimal(10000000), Decimal(4000000), "Partly")],
        title="Sample plan, 01-Oct-2026",
    )  # fmt: skip
    needed = Table(
        columns=(Column("Information needed", width=4), Column("Due", "date")),
        rows=[("Latest bank statement", DAY)],
    )
    return Report(
        client_name="Sample Family",
        client_code="CCL-000000",
        as_of=DAY,
        generated_by="Sample User",
        generated_on=DAY,
        is_draft=True,
        sections=[
            Section("cover"),
            Section(
                "summary",
                [
                    Figures(
                        [
                            Figure(f"Value {RUPEES}", Decimal(42283500), "money"),
                            Figure(f"Invested {RUPEES}", Decimal(38000000), "money"),
                            Figure(f"Gain {RUPEES}", Decimal(4283500), "money"),
                            Figure("Return on cost", Decimal("11.27"), "percent"),
                        ]
                    ),
                    Table(
                        columns=(Column("Account", width=2.4), Column("Holder", width=1.9),
                                 Column("Holdings as of", "date", 1.2), *money),
                        rows=[("ACC-001 Main account", "Sample Holder", DAY, Decimal(38000000),
                               Decimal(42283500))],
                        title="Accounts",
                        total=("Total", None, None, Decimal(38000000), Decimal(42283500)),
                    ),
                    Paragraph("Holdings outside CREST advice are not part of this report."),
                ],
            ),
            Section(
                "allocation",
                [
                    Table(
                        columns=(Column("Asset class", width=2.6), *money,
                                 Column("Share of value", "percent")),
                        rows=split,
                        title="By asset class",
                    )
                ],
            ),
            _holdings("holdings", 45),
            Section("returns", [returns]),
            Section("views", [note]),
            Section("actions", [action]),
            Section("plan_actual", [plan]),
            Section("data_requests", [needed]),
            _holdings("memo", 3),
            disclaimer_section(),
        ],
    )  # fmt: skip
