"""Compares a client's figures in IntelBook with the ones expected (PLAN.md §26.6). Pure.

Totals (accounts, sleeves, advised) agree within 0.1%, and never closer than one rupee; a single
holding agrees within one rupee. The result has a status per figure, and passes only when every
figure was given, was found on both sides and agrees: an empty sheet proves nothing.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal(0)
RUPEE = Decimal(1)
TOTAL_SHARE = Decimal("0.001")  # 0.1%
NO_SLEEVE = "No sleeve"
PMS_SHEETS = ("Equity", "Cash & Others")
MEASURES = ("invested", "value", "pnl")


# What a portal line of a PMS account counts under in the tie-out: it has no sheet of its own.
PMS_CLASSES = {
    "equity": "Equity", "unlisted_equity": "Equity", "cash": "Cash & Others",
    "payable": "Cash & Others", "fd": "Cash & Others", "bond": "Cash & Others",
    "nps": "Cash & Others", "other": "Cash & Others",
}  # fmt: skip


class Status(StrEnum):
    AGREES = "Agrees"
    DIFFERS = "Differs"
    BLANK = "Not filled in"
    NOT_IN_INTELBOOK = "Not in IntelBook"
    NOT_IN_SHEET = "Not in your sheet"
    UNCHECKED = "Cannot be checked"
    NOTED = "Differs, has a reconciliation note"
    SKIPPED = "Left out (n/a)"


# What keeps the reconciliation from passing.
OPEN = frozenset(Status) - {Status.AGREES, Status.NOTED, Status.SKIPPED}


# --- what IntelBook holds --------------------------------------------------------------------


@dataclass(frozen=True)
class Account:
    code: str
    sleeve: str | None
    is_advised: bool
    is_pms: bool
    as_of: date | None  # the date of its holdings; None without any


@dataclass(frozen=True)
class Line:
    account: str
    sheet: str | None
    names: tuple[str, ...]  # every way the holding may be written: name, name in the file, ISIN
    invested: Decimal | None
    value: Decimal
    advised: bool  # the account and the line


@dataclass(frozen=True)
class Actual:
    accounts: list[Account]
    lines: list[Line]
    pms_totals: dict[str, Decimal] = field(default_factory=dict)  # at the account's own date
    noted: frozenset[str] = frozenset()  # accounts with a reconciliation note
    pms_pct: Decimal = Decimal("0.5")
    pms_abs: Decimal = Decimal(1000)


# --- what is expected ------------------------------------------------------------------------


@dataclass(frozen=True)
class Amount:
    """A figure of the expected sheet: a number, blank, or "n/a" (left out on purpose)."""

    number: Decimal | None = None
    skipped: bool = False


@dataclass(frozen=True)
class Expected:
    """One row of the expected sheet."""

    key: str
    figures: dict[str, Amount]  # one per measure
    advised_only: bool = False
    is_advised: bool | None = None  # accounts only
    account: str | None = None  # holdings only


@dataclass(frozen=True)
class Sheet:
    accounts: list[Expected] = field(default_factory=list)
    sleeves: list[Expected] = field(default_factory=list)
    advised: Expected | None = None
    memo: Expected | None = None
    holdings: list[Expected] = field(default_factory=list)


# --- the result ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    group: str  # "Accounts", "Sleeves", "Totals", "PMS Summary", "Holdings"
    item: str
    measure: str
    status: Status
    expected: Decimal | str | None = None
    actual: Decimal | str | None = None
    remark: str = ""

    @property
    def difference(self) -> Decimal | None:
        if isinstance(self.expected, Decimal) and isinstance(self.actual, Decimal):
            return self.actual - self.expected
        return None


@dataclass(frozen=True)
class Outcome:
    checks: list[Check]

    @property
    def passed(self) -> bool:
        agreed = {c.group for c in self.checks if c.status is Status.AGREES}
        return not any(c.status in OPEN for c in self.checks) and agreed >= {
            "Accounts", "Sleeves", "Totals",
        }  # fmt: skip

    def counts(self) -> dict[str, Counter[Status]]:
        out: dict[str, Counter[Status]] = {}
        for c in self.checks:
            out.setdefault(c.group, Counter())[c.status] += 1
        return out


def key_of(text: str) -> str:
    """Letters and digits only, so that spacing, capitals and punctuation do not matter."""
    return re.sub(r"[\W_]+", "", text.casefold())


def _sums(lines: Iterable[Line]) -> tuple[dict[str, Decimal], int]:
    """Invested, value and P&L as the Client Overview adds them up (P&L over the lines that
    carry a cost), and how many lines carry none."""
    invested = value = pnl = ZERO
    uncosted = 0
    for line in lines:
        value += line.value
        if line.invested is None:
            uncosted += 1
            continue
        invested += line.invested
        pnl += line.value - line.invested
    return {"invested": invested, "value": value, "pnl": pnl}, uncosted


def _compare(
    group: str,
    item: str,
    want: Expected,
    lines: list[Line],
    *,
    needed: tuple[str, ...] = (),
    holding: bool = False,
) -> list[Check]:
    """`needed`: the figures that cannot be left out with n/a."""
    sums, uncosted = _sums(lines)
    out: list[Check] = []
    for measure in MEASURES:
        amount, actual = want.figures.get(measure, Amount()), sums[measure]
        remark = ""
        if amount.skipped and measure in needed:
            status, remark = Status.BLANK, "This figure cannot be left out"
        elif amount.skipped:
            status = Status.SKIPPED
        elif amount.number is None:
            status = Status.BLANK
        else:
            allowed = RUPEE if holding else max(RUPEE, abs(amount.number) * TOTAL_SHARE)
            agrees = abs(actual - amount.number) <= allowed
            status = Status.AGREES if agrees else Status.DIFFERS
            if not agrees and measure != "value" and uncosted:
                remark = f"{uncosted} without an Invested amount: not in Invested or P&L"
        out.append(Check(group, item, measure, status, amount.number, actual, remark))
    return out


def _accounts(actual: Actual, sheet: Sheet) -> list[Check]:
    out: list[Check] = []
    wanted = {e.key.strip().upper(): e for e in sheet.accounts}
    known = {a.code: a for a in actual.accounts}
    for code, want in wanted.items():
        account = known.get(code)
        if account is None:
            out.append(Check("Accounts", code, "account", Status.NOT_IN_INTELBOOK))
            continue
        lines = [
            ln for ln in actual.lines
            if ln.account == code and (ln.advised or not want.advised_only)
        ]  # fmt: skip
        out += _compare("Accounts", code, want, lines, needed=("value",))
        flag = {True: "Y", False: "N"}
        if want.is_advised is None:
            status = Status.BLANK
        else:
            same = want.is_advised == account.is_advised
            status = Status.AGREES if same else Status.DIFFERS
        expected = None if want.is_advised is None else flag[want.is_advised]
        out.append(Check("Accounts", code, "advised", status, expected, flag[account.is_advised]))
    for code in known:
        if code not in wanted:
            out.append(Check("Accounts", code, "account", Status.NOT_IN_SHEET))
    return out


def _sleeves(actual: Actual, sheet: Sheet) -> list[Check]:
    names = {key_of(a.sleeve or NO_SLEEVE): a.sleeve or NO_SLEEVE for a in actual.accounts}
    of_account = {a.code: key_of(a.sleeve or NO_SLEEVE) for a in actual.accounts}
    wanted = {key_of(e.key): e for e in sheet.sleeves}
    out: list[Check] = []
    for key, want in wanted.items():
        if key not in names:
            out.append(Check("Sleeves", want.key, "sleeve", Status.NOT_IN_INTELBOOK))
            continue
        lines = [
            ln for ln in actual.lines
            if of_account[ln.account] == key and (ln.advised or not want.advised_only)
        ]  # fmt: skip
        out += _compare("Sleeves", names[key], want, lines, needed=("value",))
    out += [
        Check("Sleeves", name, "sleeve", Status.NOT_IN_SHEET)
        for key, name in names.items()
        if key not in wanted
    ]
    return out


def _totals(actual: Actual, sheet: Sheet) -> list[Check]:
    out: list[Check] = []
    for item, want, advised in (
        ("Advised total", sheet.advised, True),
        ("Memo total", sheet.memo, False),
    ):
        lines = [ln for ln in actual.lines if ln.advised is advised]
        blank = Expected(item, {})
        out += _compare("Totals", item, want or blank, lines, needed=MEASURES if advised else ())
    return out


def _pms(actual: Actual) -> list[Check]:
    """The PMS tie-out of rule W-302, on what IntelBook holds."""
    out: list[Check] = []
    for account in actual.accounts:
        total = actual.pms_totals.get(account.code)
        if total is None:
            if account.is_pms and account.as_of is not None:
                remark = "No PMS Summary for the date of its holdings"
                out.append(Check("PMS Summary", account.code, "value", Status.UNCHECKED,
                                 remark=remark))  # fmt: skip
            continue
        lines = [ln for ln in actual.lines if ln.account == account.code]
        held = sum((ln.value for ln in lines if ln.sheet in PMS_SHEETS), ZERO)
        gap = abs(held - total)
        allowed = max(actual.pms_abs, abs(total) * actual.pms_pct / 100)
        if gap <= allowed:
            status = Status.AGREES
        else:
            status = Status.NOTED if account.code in actual.noted else Status.DIFFERS
        out.append(Check("PMS Summary", account.code, "value", status, total, held))
    return out


def _holdings(actual: Actual, sheet: Sheet) -> list[Check]:
    """Only for the accounts listed there; those must then be complete."""
    out: list[Check] = []
    left: dict[str, list[Line]] = {}
    for line in actual.lines:
        left.setdefault(line.account, []).append(line)
    listed: list[str] = []
    for want in sheet.holdings:
        code = (want.account or "").strip().upper()
        if code not in listed:
            listed.append(code)
        key = key_of(want.key)
        mine = [ln for ln in left.get(code, []) if key in {key_of(n) for n in ln.names}]
        item = f"{code}: {want.key}"
        if not mine:
            out.append(Check("Holdings", item, "holding", Status.NOT_IN_INTELBOOK))
            continue
        left[code] = [ln for ln in left[code] if ln not in mine]
        out += _compare("Holdings", item, want, mine, holding=True)
    for code in listed:
        for line in left.get(code, []):
            item = f"{code}: {line.names[0] if line.names else ''}"
            out.append(Check("Holdings", item, "holding", Status.NOT_IN_SHEET))
    return out


def reconcile(actual: Actual, sheet: Sheet) -> Outcome:
    return Outcome(
        [
            *_accounts(actual, sheet),
            *_sleeves(actual, sheet),
            *_totals(actual, sheet),
            *_pms(actual),
            *_holdings(actual, sheet),
        ]
    )
