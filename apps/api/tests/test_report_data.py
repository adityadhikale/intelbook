"""What a report says about a book of holdings: missing costs, foreign amounts, cash, old and
closed accounts (PLAN.md M10). Pure tests, synthetic data."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from app.analytics.marking import Marked
from app.analytics.valuation import Line, split
from app.models.account import Account
from app.models.client import Client
from app.models.holder import Holder
from app.models.holdings import Snapshot
from app.reports.content import Foreign, Paragraph, Section, Table
from app.services.portfolio import AccountFacts, Book
from app.services.report_data import _allocation, _holdings, _summary, _typed_owner

ON, TODAY = date(2026, 11, 30), date(2026, 12, 23)
HOLDER = Holder(id=uuid.uuid4(), name="Holder One")


def account(code: str, *, as_of: date | None = ON, **more: Any) -> AccountFacts:
    values = {"is_advised": True, "account_type": "demat", "provider": "Broker", **more}
    made = Account(id=uuid.uuid4(), account_code=code, **values)
    snap = Snapshot(id=uuid.uuid4(), as_of_date=as_of) if as_of else None
    return AccountFacts(made, HOLDER, snap)


def line(f: AccountFacts, value: int, invested: int | None, **more: Any) -> Line:
    values: dict[str, Any] = {
        "account_id": f.account.id, "holder_id": HOLDER.id, "sleeve": None,
        "instrument_id": uuid.uuid4(), "instrument_name": "Alpha", "isin": None,
        "asset_class": "equity", "sector": None, "currency": "INR", "quantity": Decimal(10),
        "avg_cost": Decimal(5), "advised": True, **more,
    }  # fmt: skip
    cost = None if invested is None else Decimal(invested)
    return Line(value=Decimal(value), invested=cost, **values)


def book(accounts: list[AccountFacts], lines: list[Line]) -> Book:
    return Book(Client(name="Dummy", client_code="CCL-000001"), ON, accounts, lines)


def words(section: Section) -> str:
    return " ".join(b.text for b in section.blocks if isinstance(b, Paragraph))


def tables(section: Section) -> list[Table]:
    return [b for b in section.blocks if isinstance(b, Table)]


def summary(b: Book, **more: Any) -> Section:
    advised, memo = split(b.lines)
    return _summary(b, advised, memo, 35, **{"with_memo": False, "today": TODAY, **more})


def test_missing_costs_are_left_out_of_the_gain_and_said_so_in_each_section() -> None:
    a = account("ACC-1")
    b = book([a], [line(a, 120, 100), line(a, 50, None)])
    advised, _ = split(b.lines)
    (table,) = tables(_holdings("holdings", b, advised))
    assert table.total is not None
    assert table.total[4:] == (Decimal(100), Decimal(170), Decimal(20), Decimal(20))
    # A holding without a cost has no gain, rather than a gain of 0.
    assert [r[4:7] for r in table.rows] == [
        (Decimal(100), Decimal(120), Decimal(20)), (None, Decimal(50), None),
    ]  # fmt: skip
    for section in (summary(b), _holdings("holdings", b, advised), _allocation(b, advised)):
        assert "1 holding has no recorded cost" in words(section)
    alone = book([a], [line(a, 50, None)])
    (table,) = tables(_holdings("holdings", alone, alone.lines))
    assert table.total is not None and table.total[4:] == (None, Decimal(50), None, None)


def test_foreign_costs_name_their_currency_and_cash_has_no_quantity() -> None:
    a = account("ACC-1")
    b = book([a], [
        line(a, -20, None, asset_class="payable", instrument_name="Fee payable"),
        line(a, 900, 800, currency="USD", avg_cost=Decimal("1.5")),
    ])  # fmt: skip
    (table,) = tables(_holdings("holdings", b, b.lines))
    share, payable = table.rows  # cash and payables come last
    assert share[2:4] == (Decimal(10), Foreign(Decimal("1.5"), "USD"))
    assert payable[1:4] == ("Payable", None, None)
    by_class = tables(_allocation(b, b.lines))[0]
    shares = [r[3] for r in by_class.rows]
    assert all(isinstance(s, Decimal) for s in shares)
    assert sum(s for s in shares if isinstance(s, Decimal)) == Decimal(100)


def test_the_summary_names_old_closed_and_empty_accounts() -> None:
    shut_memo = account("ACC-SHUTMEMO", is_advised=False, closed_on=date(2026, 12, 15))
    old = account("ACC-OLD", as_of=date(2026, 9, 1))
    closed = account("ACC-SHUT", closed_on=date(2026, 12, 15))
    later = account("ACC-LATER", closed_on=date(2027, 1, 15))
    none, outside = account("ACC-NONE", as_of=None), account("ACC-MEMO", is_advised=False)
    bare = account("ACC-BARE")
    b = book([old, closed, later, none, outside, bare, shut_memo],
             [line(old, 10, 10), line(closed, 20, 20), line(later, 1, 1),
              line(outside, 5, 5, advised=False)])  # fmt: skip
    text = words(summary(b))
    assert "35 days older than this report: ACC-OLD (01-Sep-2026)." in text
    assert "Closed after the date of this report: ACC-SHUT (15-Dec-2026)." in text
    assert "No holdings are recorded by this date for: ACC-NONE." in text
    assert "Holdings outside CREST advice are not part of this report." in text
    assert "not part of this report" not in words(summary(b, with_memo=True))
    (table,) = tables(summary(b))
    values = {r[0]: r[5] for r in table.rows}
    assert values == {"ACC-OLD": 10, "ACC-SHUT": 20, "ACC-LATER": 1, "ACC-BARE": 0}
    assert table.total is not None and table.total[5] == 31


def test_the_summary_says_how_the_values_were_found() -> None:
    a = account("ACC-1")
    marks = [
        Marked(Decimal(1), True, ON), Marked(Decimal(1), True, date(2026, 11, 2), True),
        Marked(Decimal(1), False, ON, check=True), Marked(Decimal(1), False),
    ]  # fmt: skip
    names = ["Alpha", "Beta", "Gamma", "Delta"]
    lines = [line(a, 1, 1, instrument_name=n, price=p) for n, p in zip(names, marks, strict=True)]
    b = book([a], lines)
    text = words(summary(b))
    for section in (_holdings("memo", b, lines), _allocation(b, lines)):  # may be sent alone
        assert "bonus issue: Gamma." in words(section)
    assert "2 of 4 holdings are valued at the last market price up to 30-Nov-2026" in text
    assert "Valued at an old market price: Beta." in text
    assert "bonus issue: Gamma." in text
    assert "market price" not in words(summary(book([a], [line(a, 1, 1)])))


def test_a_typed_owner_never_names_a_user() -> None:
    users = ["Anita D'Souza", "A.K. Sharma", "R Shah", "CREST Admin"]
    for typed, seen in {
        "anita  d'souza": "CREST", "A K Sharma": "CREST", "CREST admin": "CREST",
        "crest": "CREST", "Anita": None, "D'Souza": None, "A.K.": None, "Mrs Shah": None,
        "S. R. Family office": "S. R. Family office", "The accountant": "The accountant",
        "CREST team": "CREST team", "-": "-",
    }.items():  # fmt: skip
        assert _typed_owner(typed, users) == seen, typed
    assert _typed_owner(None, users) is None
    # The whole name wins over a namesake who comes first.
    assert _typed_owner("Anita Rao", ["Anita Shah", "Anita Rao"]) == "CREST"


def test_a_client_with_nothing_advised_still_reads_well() -> None:
    a = account("ACC-1", is_advised=False)
    b = book([a], [line(a, 5, 5, advised=False)])
    assert words(_allocation(b, [])) == "There are no advised holdings on this date."
    assert words(_holdings("holdings", b, [])) == "There are no such holdings on this date."
