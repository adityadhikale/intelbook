"""What goes into a client report, gathered through the same calculations as the client page
(PLAN.md M10, §20.7 step 1).

Never included: reconciliation notes, internal notes (clients, holders, accounts, holdings, plan
lines and their source text), firm views, the expected return of a plan line, the reasoning
behind a view, audit data, PANs and account numbers, and the names of IntelBook users other than
the person who made the report.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import aggregate as agg
from app.analytics import valuation as val
from app.models.advisory import ActionItem, ClientView, DataRequest, ReviewNote
from app.models.instrument import Instrument
from app.models.user import User
from app.reports.content import (
    AUTHOR,
    DISCLAIMER,
    Block,
    Column,
    Figure,
    Figures,
    Foreign,
    Paragraph,
    Report,
    ReportError,
    Section,
    Table,
    Value,
    chosen,
    day,
    disclaimer_section,
)
from app.services import app_settings, performance, plan_actual, portfolio
from app.services.portfolio import AccountFacts, Book

ASSET_CLASSES = {
    "equity": "Equity", "unlisted_equity": "Unlisted equity", "mutual_fund": "Mutual fund",
    "etf": "ETF", "reit": "REIT", "invit": "InvIT", "us_equity": "US equity",
    "offshore_fund": "Offshore fund", "aif": "AIF", "bond": "Bond", "fd": "FD", "nps": "NPS",
    "cash": "Cash", "payable": "Payable", "structured": "Structured", "other": "Other",
}  # fmt: skip
ACCOUNT_TYPES = {
    "demat": "Demat", "pms": "PMS", "mf_platform": "MF Platform", "mf_folio": "MF Folio",
    "etf_demat": "ETF Demat", "offshore_fund": "Offshore Fund", "us_broker": "US Broker",
    "aif": "AIF", "bank": "Bank", "nps": "NPS", "bond": "Bonds", "fd": "FD", "other": "Other",
}  # fmt: skip
TODAY_NOTE = "As recorded in IntelBook on {day}, whatever the date of the holdings."
HOLDING_COLUMNS = (
    Column("Instrument", width=3.1), Column("Class", width=1.2),
    Column("Quantity", "quantity", 1.3), Column("Average cost", "quantity", 1.3),
    Column("Invested (\u20b9)", "money", 1.5), Column("Value (\u20b9)", "money", 1.5),
    Column("Gain (\u20b9)", "money", 1.4), Column("Return on cost", "percent", 1.1),
)  # fmt: skip


def _label(code: str | None) -> str | None:
    return code.replace("_", " ").capitalize() if code else None


def _known(t: val.Totals, amount: Decimal) -> Decimal | None:
    """Cost and gain are unknown, not zero, when no line carries a cost."""
    return None if t.lines and t.lines == t.lines_without_cost else amount


def _words(name: str) -> list[str]:
    return re.findall(r"\w+", name.casefold())


def _typed_owner(typed: str | None, users: list[str]) -> str | None:
    """What the client sees for an owner that was typed. An IntelBook user's name is CREST. Part
    of one (a first name, or only initials) may be that user or someone on the client's side, so
    it is left out rather than guessed."""
    own = _words(typed or "")
    firm = AUTHOR.casefold()
    names = [_words(u) for u in users]
    if own == [firm] or (own and own in names):
        return AUTHOR
    for name in names:
        shared = set(own) & set(name) - {firm}
        if any(len(w) > 1 for w in shared) or (own and all(len(w) == 1 for w in own)
                                               and shared == set(own)):  # fmt: skip
            return None
    return typed


async def _owner_names(db: AsyncSession, items: list[ActionItem]) -> dict[uuid.UUID, str | None]:
    users = list((await db.execute(select(User.full_name))).scalars()) if items else []
    return {a.id: AUTHOR if a.owner_user_id else _typed_owner(a.owner_text, users) for a in items}


def _cost_note(t: val.Totals) -> str | None:
    if not t.lines_without_cost:
        return None
    n = t.lines_without_cost
    return (
        f"{n} holding{'s have' if n > 1 else ' has'} no recorded cost: the invested amount, gain "
        "and return on cost are worked out without "
        f"{'them' if n > 1 else 'it'}, and the value includes {'them' if n > 1 else 'it'}."
    )


def _price_notes(lines: list[val.Line], as_of: date) -> list[Block]:
    """How the values were found, once some of them are market prices."""
    p = val.pricing(len(lines), (x.price for x in lines))
    out: list[Block] = []
    if p.latest:
        out.append(
            Paragraph(
                f"{p.priced} of {p.lines} holdings are valued at the last market price up to "
                f"{day(as_of)} (newest price: {day(p.latest)}); the others at the value recorded "
                "with the holdings."
            )
        )
    stale = {x.instrument_name for x in lines if x.price and x.price.priced and x.price.stale}
    check = {x.instrument_name for x in lines if x.price and x.price.check}
    for text, names in (
        ("Valued at an old market price", stale),
        ("Kept at the recorded value because the market price fell sharply, which can be a share "
         "split or a bonus issue", check),
    ):  # fmt: skip
        if names:
            out.append(Paragraph(f"{text}: {', '.join(sorted(names))}."))
    return out


def _summary(book: Book, advised: list[val.Line], memo: list[val.Line], stale_days: int,
             *, with_memo: bool, today: date) -> Section:  # fmt: skip
    t = val.totals(advised)
    blocks: list[Block] = [
        Figures(
            [
                Figure("Value (\u20b9)", t.value, "money"),
                Figure("Invested (\u20b9)", _known(t, t.invested), "money"),
                Figure("Gain (\u20b9)", _known(t, t.pnl), "money"),
                Figure("Return on cost", t.return_on_cost, "percent"),
            ]
        )
    ]
    if note := _cost_note(t):
        blocks.append(Paragraph(note))
    blocks += _price_notes(advised, book.as_of)
    by_account = val.group_by(advised, lambda x: x.account_id)
    rows: list[tuple[Value, ...]] = []
    old: list[str] = []
    for f in book.accounts:
        lines = by_account.get(f.account.id, [])
        # An advised account that holds nothing advised is listed with 0, as on the client page.
        if f.snapshot is None or not (lines or f.account.is_advised):
            continue
        own = val.totals(lines)
        rows.append(
            (_account_name(f), f.holder.name, _account_type(f), f.snapshot.as_of_date,
             _known(own, own.invested), own.value)
        )  # fmt: skip
        if val.is_stale(f.snapshot.as_of_date, book.as_of, stale_days):
            old.append(f"{f.account.account_code} ({day(f.snapshot.as_of_date)})")
    blocks.append(
        Table(
            columns=(
                Column("Account", width=2.4), Column("Holder", width=1.9), Column("Type"),
                Column("Holdings as of", "date", 1.2), Column("Invested (\u20b9)", "money", 1.4),
                Column("Value (\u20b9)", "money", 1.4),
            ),
            rows=rows,
            title="Accounts",
            total=("Total", None, None, None, _known(t, t.invested), t.value),
        )
    )  # fmt: skip
    if old:
        blocks.append(
            Paragraph(f"Holdings more than {stale_days} days older than this report: "
                      f"{', '.join(old)}.")
        )  # fmt: skip
    closed = [
        f"{f.account.account_code} ({day(f.account.closed_on)})"
        for f in book.accounts
        if f.account.is_advised and f.account.closed_on is not None and f.account.closed_on <= today
    ]  # only accounts still open on the report date are in the book
    if closed:
        blocks.append(Paragraph(f"Closed after the date of this report: {', '.join(closed)}."))
    missing = [f for f in book.accounts if f.snapshot is None and f.account.is_advised]
    if missing:
        names = ", ".join(_account_name(f) for f in missing)
        blocks.append(Paragraph(f"No holdings are recorded by this date for: {names}."))
    if memo and not with_memo:
        blocks.append(Paragraph("Holdings outside CREST advice are not part of this report."))
    return Section("summary", blocks)


def _account_name(f: AccountFacts) -> str:
    return f"{f.account.account_code} {f.account.label or ''}".strip()


def _account_type(f: AccountFacts) -> str:
    return ACCOUNT_TYPES.get(f.account.account_type, f.account.account_type)


def _allocation(book: Book, advised: list[val.Line]) -> Section:
    whole = val.totals(advised).value
    holders = {f.holder.id: f.holder.name for f in book.accounts}

    def table(title: str, heading: str, key: Callable[[val.Line], object],
              label: Callable[[val.Line], str]) -> Table:  # fmt: skip
        groups = val.group_by(advised, key)
        found = [(label(lines[0]), val.totals(lines)) for lines in groups.values()]
        found.sort(key=lambda x: (-x[1].value, x[0].casefold()))
        return Table(
            columns=(
                Column(heading, width=2.6), Column("Invested (\u20b9)", "money", 1.4),
                Column("Value (\u20b9)", "money", 1.4), Column("Share of value", "percent"),
            ),
            rows=[
                (name, _known(t, t.invested), t.value, agg.share(t.value, whole))
                for name, t in found
            ],
            title=title,
        )  # fmt: skip

    blocks: list[Block] = [
        table("By asset class", "Asset class", lambda x: x.asset_class,
              lambda x: ASSET_CLASSES.get(x.asset_class, x.asset_class)),
        table("By sleeve", "Sleeve", lambda x: x.sleeve, lambda x: x.sleeve or "No sleeve"),
        table("By holder", "Holder", lambda x: x.holder_id, lambda x: holders[x.holder_id]),
    ]  # fmt: skip
    if not advised:
        return Section("allocation", [Paragraph("There are no advised holdings on this date.")])
    if note := _cost_note(val.totals(advised)):
        blocks.append(Paragraph(note))
    blocks += _price_notes(advised, book.as_of)
    return Section("allocation", blocks)


def _holding(line: val.Line) -> tuple[Value, ...]:
    balance = line.asset_class in agg.BALANCE_CLASSES  # cash has no quantity or average cost
    t = val.totals([line])
    cost: Value = line.avg_cost
    if line.avg_cost is not None and line.currency != "INR":
        cost = Foreign(line.avg_cost, line.currency)
    name = f"{line.instrument_name}\n{line.isin}" if line.isin else line.instrument_name
    return (
        name, ASSET_CLASSES.get(line.asset_class, line.asset_class),
        None if balance else line.quantity, None if balance else cost,
        line.invested, line.value, _known(t, t.pnl), t.return_on_cost,
    )  # fmt: skip


def _holdings(key: str, book: Book, lines: list[val.Line]) -> Section:
    by_account = val.group_by(lines, lambda x: x.account_id)
    blocks: list[Block] = []
    for f in book.accounts:
        own = by_account.get(f.account.id)
        if not own or f.snapshot is None:
            continue
        t = val.totals(own)
        own.sort(key=lambda x: (x.asset_class in agg.BALANCE_CLASSES, -x.value))
        note = (
            f"{f.holder.name} \u00b7 {f.account.provider} \u00b7 {_account_type(f)} \u00b7 "
            f"holdings as of {day(f.snapshot.as_of_date)}"
        )
        blocks.append(
            Table(
                columns=HOLDING_COLUMNS,
                rows=[_holding(x) for x in own],
                title=_account_name(f),
                note=note,
                total=("Total", None, None, None, _known(t, t.invested), t.value,
                       _known(t, t.pnl), t.return_on_cost),
            )
        )  # fmt: skip
        if missing := _cost_note(t):
            blocks.append(Paragraph(missing))
    if blocks:
        blocks += _price_notes(lines, book.as_of)
    return Section(key, blocks or [Paragraph("There are no such holdings on this date.")])


def _or_none(table: Table, today: date) -> list[Block]:
    if not table.rows:
        return [Paragraph("Nothing is recorded.")]
    return [Paragraph(TODAY_NOTE.format(day=day(today))), table]


async def _views(db: AsyncSession, client_id: uuid.UUID, today: date) -> Section:
    views = (
        await db.execute(
            select(ClientView.view, ClientView.effective_from, Instrument.name)
            .join(Instrument, Instrument.id == ClientView.instrument_id)
            .where(
                ClientView.client_id == client_id,
                ClientView.superseded_by.is_(None),
                ClientView.is_deleted.is_(False),
            )
            .order_by(Instrument.name)
        )
    ).all()
    notes = (
        await db.execute(
            select(ReviewNote)
            .where(
                ReviewNote.client_id == client_id,
                ReviewNote.is_deleted.is_(False),
                ReviewNote.status != "closed",
            )
            .order_by(ReviewNote.created_at, ReviewNote.id)
        )
    ).scalars()
    view_table = Table(
        columns=(Column("Instrument", width=3), Column("CREST view"), Column("Since", "date")),
        rows=[(name, _label(view), since) for view, since, name in views],
        title="CREST views",
    )
    note_table = Table(
        columns=(
            Column("Theme"), Column("Scope"), Column("What the data shows"),
            Column("Suggested direction"), Column("Priority"), Column("Meeting date", "date"),
            Column("Next review", "date"), Column("Status"),
        ),
        rows=[
            (n.theme, n.scope, n.observation, n.direction, _label(n.priority), n.meeting_date,
             n.next_review_date, _label(n.status))
            for n in notes
        ],
        title="Review notes",
        blocks=True,
    )  # fmt: skip
    tables: list[Block] = [t for t in (view_table, note_table) if t.rows]
    if not tables:
        return Section("views", [Paragraph("Nothing is recorded.")])
    return Section("views", [Paragraph(TODAY_NOTE.format(day=day(today))), *tables])


async def _actions(db: AsyncSession, client_id: uuid.UUID, today: date) -> Section:
    found = (
        await db.execute(
            select(ActionItem)
            .where(
                ActionItem.client_id == client_id,
                ActionItem.is_deleted.is_(False),
                ActionItem.status != "dropped",
            )
            .order_by(ActionItem.due_date.asc().nulls_last(), ActionItem.created_at, ActionItem.id)
        )
    ).scalars()
    items = list(found)
    owners = await _owner_names(db, items)
    table = Table(
        columns=(
            Column("Action"), Column("Detail"), Column("Owner"), Column("Timing"),
            Column("Due", "date"), Column("Priority"), Column("Status"),
        ),
        rows=[
            (a.title, a.detail, owners[a.id], a.timing, a.due_date,
             _label(a.priority), _label(a.status))
            for a in items
        ],
        blocks=True,
    )  # fmt: skip
    return Section("actions", _or_none(table, today))


PERIODS = {
    "MTD": "Month to date", "QTD": "Quarter to date", "FYTD": "Financial year to date",
    "YTD": "Year to date", "1M": "1 month", "3M": "3 months", "6M": "6 months", "1Y": "1 year",
    "3Y": "3 years (per year)", "5Y": "5 years (per year)", "SI": "Since first holdings",
}  # fmt: skip
STATES = {
    "dropped": "Dropped", "not_started": "Not started", "partly": "Partly", "reached": "Reached",
    "over": "Above target", "unknown": "Cost not known",
}  # fmt: skip


def _points(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _on(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _returns(data: dict[str, Any]) -> Section:
    """What the performance page shows on the report date, for the client and its accounts."""
    if data["updating"]:
        raise ReportError(
            "The returns of this client are still being worked out. Try again in a few minutes, "
            "or leave the returns section out."
        )
    rows = [r for r in data["rows"] if r["isAdvised"]]
    whole = next(r for r in rows if r["level"] == "client")
    found = [r for r in whole["returns"] if r["value"] is not None]
    if not found:
        return Section("returns", [Paragraph("There is not enough history for a return yet.")])
    numbers = (
        Column("Before CREST fee", "percent", 1.3), Column("After CREST fee", "percent", 1.3),
        Column("Benchmark", "percent", 1.2),
    )  # fmt: skip

    def figures(r: dict[str, Any]) -> tuple[Value, ...]:
        return (_points(r["value"]), _points(r["net"]), _points(r["benchmark"]))

    blocks: list[Block] = [
        Table(
            columns=(Column("Period", width=2.2), Column("From", "date", 1.2),
                     Column("To", "date", 1.2), *numbers),
            rows=[(PERIODS.get(r["period"], r["period"].replace("-Q", " Q")), _on(r["start"]),
                   _on(r["end"]), *figures(r)) for r in found],
            title="Advised holdings",
        )
    ]  # fmt: skip
    since = [
        (row["label"], r)
        for row in rows
        if row["level"] == "account"
        for r in row["returns"]
        if r["period"] == "SI" and r["value"] is not None
    ]
    if since:
        blocks.append(
            Table(
                columns=(Column("Account", width=2.2), Column("From", "date", 1.2),
                         Column("To", "date", 1.2), *numbers),
                rows=[(label, _on(r["start"]), _on(r["end"]), *figures(r)) for label, r in since],
                title="By account, since first holdings",
            )
        )  # fmt: skip
    notes = [
        f"Benchmark: {data['benchmarkName']}."
        if data["benchmarkLoaded"]
        else "No benchmark values are recorded for these dates.",
        "Returns over more than a year are per year.",
    ]
    shown = [*found, *(r for _, r in since)]
    if any(r["net"] is None for r in shown):
        notes.append("A return after CREST's fee is shown only where the fee is recorded.")
    if any(r["estimatedFlows"] or r["quality"] == "estimated" for r in shown):
        notes.append(
            "Some returns are estimates: money in and out was worked out from the change in cost, "
            "or a value was carried from an earlier day."
        )
    if any(r["partial"] for r in shown):
        notes.append("Some periods start later than their name says; see the From date.")
    return Section("returns", [*blocks, *(Paragraph(n) for n in notes)])


def _plan_table(plan: dict[str, Any]) -> list[Block]:
    rows: list[tuple[Value, ...]] = []
    for x in plan["lines"]:
        if x["state"] == "dropped":
            continue
        what = x["productName"] or ASSET_CLASSES.get(x["assetClass"], x["assetClass"])
        narrowed = " \u00b7 ".join(v for v in (x["holderName"], x["accountCode"]) if v)
        state = STATES[x["state"]] + (" (overdue)" if x["overdue"] else "")
        rows.append(
            (f"{what}\n{narrowed}" if narrowed else what, _label(x["lineType"]),
             _on(x["deployByDate"]), _points(x["targetAmount"]), _points(x["actualAmount"]),
             _points(x["targetPct"]), _points(x["actualPct"]), state)
        )  # fmt: skip
    title = f"{plan['planName']}, {day(date.fromisoformat(plan['planDate']))}"
    if not rows:
        return [Paragraph(f"{title}: every line was dropped.")]
    out: list[Block] = [
        Table(
            columns=(
                Column("Planned for", width=2.2), Column("Type", width=1.1),
                Column("Deploy by", "date", 1.2), Column("Target (\u20b9)", "money", 1.4),
                Column("So far (\u20b9)", "money", 1.4), Column("Target share", "percent", 1),
                Column("Share now", "percent", 1), Column("State", width=1.3),
            ),
            rows=rows,
            title=title,
        )
    ]  # fmt: skip
    if any(x["overlaps"] for x in plan["lines"]):
        out.append(Paragraph("Some holdings count towards more than one line of this plan."))
    if late := sorted({a["accountCode"] for x in plan["lines"] for a in x["lateAccounts"]}):
        out.append(
            Paragraph(
                "Holdings of these accounts were first recorded after the plan date and count "
                f"as new money: {', '.join(late)}."
            )
        )
    return out


async def _plan_actual(db: AsyncSession, client_id: uuid.UUID, book: Book, today: date) -> Section:
    plans = await plan_actual.active_plans(db, client_id, book.as_of, book)
    begun = [p for p in plans if not p["planDateAhead"]]  # not a plan yet on the report date
    if not begun:
        return Section("plan_actual", [Paragraph("Nothing is recorded.")])
    blocks: list[Block] = [
        Paragraph(
            f"The plan is as recorded in IntelBook on {day(today)}; what is held is as of "
            f"{day(book.as_of)}. New money and switches count the money added since the plan "
            "date; other lines count the value held. A share is of all advised holdings."
        )
    ]
    for plan in begun:
        blocks += _plan_table(plan)
    return Section("plan_actual", blocks)


async def _data_requests(db: AsyncSession, client_id: uuid.UUID, today: date) -> Section:
    items = (
        await db.execute(
            select(DataRequest)
            .where(
                DataRequest.client_id == client_id,
                DataRequest.is_deleted.is_(False),
                DataRequest.status.in_(("open", "pending_client")),
            )
            .order_by(DataRequest.due_date.asc().nulls_last(), DataRequest.created_at)
        )
    ).scalars()
    table = Table(
        columns=(
            Column("Information needed", width=4), Column("Requested on", "date"),
            Column("Due", "date"),
        ),
        rows=[(r.item, r.requested_on, r.due_date) for r in items],
    )  # fmt: skip
    return Section("data_requests", _or_none(table, today))


async def gather(
    db: AsyncSession, client_id: uuid.UUID, as_of: date, sections: list[str], generated_by: str
) -> Report:
    book = await portfolio.load(db, client_id, as_of)
    stale_days = await app_settings.whole_number(db, "stale_account_days")
    advised, memo = val.split(book.lines)
    today = portfolio.today_ist()
    keys = chosen(sections)
    out: list[Section] = []
    for key in keys:
        if key == "summary":
            out.append(
                _summary(book, advised, memo, stale_days, with_memo="memo" in keys, today=today)
            )
        elif key == "allocation":
            out.append(_allocation(book, advised))
        elif key == "holdings":
            out.append(_holdings(key, book, advised))
        elif key == "memo":
            out.append(_holdings(key, book, memo))
        elif key == "views":
            out.append(await _views(db, client_id, today))
        elif key == "returns":
            out.append(_returns(await performance.client_performance(db, client_id, as_of)))
        elif key == "actions":
            out.append(await _actions(db, client_id, today))
        elif key == "plan_actual":
            out.append(await _plan_actual(db, client_id, book, today))
        elif key == "data_requests":
            out.append(await _data_requests(db, client_id, today))
        elif key == "disclaimer":
            out.append(disclaimer_section())
        else:
            out.append(Section("cover"))
    return Report(
        client_name=book.client.name,
        client_code=book.client.client_code,
        as_of=as_of,
        generated_by=generated_by,
        generated_on=today,
        sections=out,
        is_draft=not DISCLAIMER,
    )
