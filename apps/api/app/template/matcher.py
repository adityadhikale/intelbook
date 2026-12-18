"""Instrument matching and the checks that need the matched instrument
(PLAN.md §10.2 steps 9 and 10, §10.6, §11.3 W-310 to W-312, §11.4).

Pure: the caller loads the instruments the file mentions (and, for fuzzy matching, the pool of
instruments of the right asset classes) and gets back, for every holding line, how it matched
and the issues to show. Steps, in order, stop at the first hit:

1. ISIN exact.
2. NSE symbol, BSE code or ticker exact (the Exchange Symbol column), AMFI code exact (the AMFI
   Code column). A code is looked up only in its own column's namespace, and when several
   instruments carry it the one whose asset class belongs on the sheet is taken.
3. Normalised name equal to a stored name alias.
4. Fuzzy name match (rapidfuzz) against instruments of the sheet's asset classes: at or above
   the auto threshold it is suggested (W-320); from the candidate threshold up, the top three
   are offered (D-321); below that nothing is offered (D-322).

A match whose instrument carries a different ISIN from the one in the file is not taken
silently (D-324). Picking, confirming or creating an instrument is the review screen's job
(week 5); nothing here writes anything.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from rapidfuzz import fuzz, process

from app.services.instruments import normalise_name
from app.template.reader import Issue, Level, ReadResult, Row, shown
from app.template.spec import Sheet
from app.template.validate import ISIN_SHAPE

MatchStatus = Literal["matched", "suggested", "candidates", "none", "created"]
Method = Literal["isin", "code", "alias", "fuzzy", "manual", "created"]
MAX_CANDIDATES = 3
ISIN_NAME_FLOOR = 60  # D-324: an ISIN whose instrument's name scores below this needs a look
# Distinct names scored per file. A name costs about 8 ms against a pool of 40,000 instruments,
# so this is well under two minutes; past it the file must be split (E-002).
MAX_FUZZY_QUERIES = 10_000
NOISE_WORDS = frozenset({"plan", "option"})  # carry no meaning in a scheme's name


@dataclass(frozen=True)
class Candidate:
    """An instrument as the matcher sees it. Merged instruments never appear: the loader
    follows a merge to the instrument it ended in."""

    id: uuid.UUID
    name: str
    asset_class: str
    status: str
    isin: str | None = None
    exchange: str | None = None  # where it is listed, if anywhere


@dataclass(frozen=True)
class Scored:
    instrument: Candidate
    score: Decimal


@dataclass(frozen=True)
class Index:
    """The exact-match lookups for the codes and names a file mentions. A code maps to every
    instrument that carries it, live ones first."""

    by_isin: Mapping[str, Candidate] = field(default_factory=dict)
    by_symbol: Mapping[str, tuple[Candidate, ...]] = field(default_factory=dict)  # NSE, BSE, ticker
    by_amfi: Mapping[str, tuple[Candidate, ...]] = field(default_factory=dict)
    by_alias: Mapping[str, Candidate] = field(default_factory=dict)


@dataclass(frozen=True)
class Thresholds:
    auto: float = 90
    candidate: float = 75


@dataclass(frozen=True)
class Line:
    """What a holding row says about its instrument, and the fields the checks need."""

    sheet: str
    row: int
    name: str
    isin: str | None
    symbol: str | None  # the Exchange Symbol, or the ticker on the Global sheet
    amfi: str | None
    account_code: str | None
    is_listed: bool | None
    currency: str | None


@dataclass(frozen=True)
class LineMatch:
    sheet: str
    row: int
    status: MatchStatus
    method: Method | None = None
    instrument: Candidate | None = None
    score: Decimal | None = None
    candidates: tuple[Scored, ...] = ()


@dataclass(frozen=True)
class Override:
    """A person's decision for one line: the instrument picked, or None to create a new one
    (it is inserted as unverified at commit)."""

    instrument: Candidate | None


@dataclass
class Outcome:
    matches: list[LineMatch] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


# --- reading the lines -----------------------------------------------------------------------


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):  # 119551, 119551.0 and 1.19551E+5 are one code
        value = format(value.normalize(), "f")
    text = str(value).strip().upper()
    return text or None


def fuzzy_key(name: str) -> str:
    """The name as compared in step 4: normalised, "limited" as "ltd", filler words dropped."""
    words = [w for w in normalise_name(name).split() if w not in NOISE_WORDS]
    return " ".join("ltd" if w == "limited" else w for w in words)


def _sorted_key(name: str) -> str:
    """The fuzzy key with its words in order. Comparing two of these with `fuzz.ratio` is
    `token_sort_ratio`, but the sorting is done once per name, not once per comparison."""
    return " ".join(sorted(fuzzy_key(name).split()))


def lines_of(result: ReadResult) -> list[Line]:
    """Every holding row that names an instrument, across the holdings sheets."""
    if result.spec is None:
        return []
    lines: list[Line] = []
    for sheet in result.spec.spec.sheets:
        if sheet.apply != "holdings_snapshot":
            continue
        for row in result.sheets.get(sheet.name, []):
            line = _line(sheet, row)
            if line is not None:
                lines.append(line)
    return lines


def _line(sheet: Sheet, row: Row) -> Line | None:
    name = row.values.get("instrument_name")
    if not isinstance(name, str) or not name.strip():
        return None
    isin = _text(row.values.get("isin"))
    symbol = _text(row.values.get("exchange_symbol"))
    mixed = _text(row.values.get("isin_or_ticker"))  # the Global sheet: an ISIN or a ticker
    if mixed is not None:
        if ISIN_SHAPE.fullmatch(mixed):
            isin = isin or mixed
        else:
            symbol = symbol or mixed
    if isin is not None and not ISIN_SHAPE.fullmatch(isin):
        isin = None  # a malformed ISIN is E-220 already; it does not take part in matching
    listed = row.values.get("is_listed")
    return Line(
        sheet=sheet.name,
        row=row.number,
        name=name.strip(),
        isin=isin,
        symbol=symbol,
        amfi=_text(row.values.get("amfi_code")),
        account_code=_text(row.values.get("account_code")),
        is_listed=listed if isinstance(listed, bool) else None,
        currency=_text(row.values.get("currency")),
    )


@dataclass(frozen=True)
class Wanted:
    isins: set[str]
    symbols: set[str]
    amfi: set[str]
    names: set[str]


def wanted(lines: Sequence[Line]) -> Wanted:
    """What to look up in the database."""
    names = {normalise_name(line.name) for line in lines}
    return Wanted(
        isins={line.isin for line in lines if line.isin},
        symbols={line.symbol for line in lines if line.symbol},
        amfi={line.amfi for line in lines if line.amfi},
        names={n for n in names if n},
    )


# --- matching --------------------------------------------------------------------------------


def _pick(found: tuple[Candidate, ...] | None, allowed: Collection[str]) -> Candidate | None:
    """Of the instruments sharing a code, the first whose asset class belongs on the sheet."""
    if not found:
        return None
    return next((c for c in found if c.asset_class in allowed), found[0])


def exact_match(
    line: Line, index: Index, allowed: Collection[str] = ()
) -> tuple[Literal["isin", "code", "alias"], Candidate] | None:
    """Steps 1 to 3."""
    if line.isin and (hit := index.by_isin.get(line.isin)) is not None:
        return "isin", hit
    if line.symbol and (hit := _pick(index.by_symbol.get(line.symbol), allowed)) is not None:
        return "code", hit
    if line.amfi and (hit := _pick(index.by_amfi.get(line.amfi), allowed)) is not None:
        return "code", hit
    if (hit := index.by_alias.get(normalise_name(line.name))) is not None:
        return "alias", hit
    return None


def _score(a: str, b: str) -> Decimal:
    return Decimal(str(round(fuzz.ratio(_sorted_key(a), _sorted_key(b)), 2)))


class _Pool:
    """The fuzzy candidates for one sheet: instruments of its allowed asset classes."""

    def __init__(self, instruments: Sequence[Candidate]) -> None:
        self.instruments = list(instruments)
        self.keys = [_sorted_key(i.name) for i in self.instruments]

    def best(self, name: str, thresholds: Thresholds) -> tuple[Scored, ...]:
        query = _sorted_key(name)
        if not self.instruments or not query:
            return ()
        found = process.extract(
            query,
            self.keys,
            scorer=fuzz.ratio,
            limit=MAX_CANDIDATES,
            score_cutoff=thresholds.candidate,
        )
        return tuple(
            Scored(self.instruments[position], Decimal(str(round(score, 2))))
            for _key, score, position in found
        )


def match_lines(
    result: ReadResult,
    lines: Sequence[Line],
    index: Index,
    pool: Sequence[Candidate],
    thresholds: Thresholds,
    account_currency: Mapping[str, str],
    overrides: Mapping[tuple[str, int], Override] | None = None,
) -> Outcome:
    """Match every line and run the checks that need the instrument."""
    spec = result.spec.spec if result.spec else None
    allowed = spec.sheet_asset_classes if spec else {}
    pools: dict[str, _Pool] = {}
    cache: dict[tuple[str, str], tuple[Scored, ...]] = {}
    outcome = Outcome()
    skipped = 0
    for line in lines:
        classes = allowed.get(line.sheet, [])
        decided = (overrides or {}).get((line.sheet, line.row))
        if decided is not None:  # a person has decided: no suggestion, no question
            picked = decided.instrument
            outcome.matches.append(
                LineMatch(
                    line.sheet,
                    line.row,
                    "matched" if picked is not None else "created",
                    "manual" if picked is not None else "created",
                    picked,
                )
            )
            if picked is not None:
                _checks(line, picked, spec.sheets if spec else [], allowed, outcome)
            _currency_check(line, account_currency, outcome)
            continue
        hit = exact_match(line, index, classes)
        if hit is not None:
            method, instrument = hit
            match = LineMatch(line.sheet, line.row, "matched", method, instrument, Decimal(100))
            if method == "isin":
                _isin_name_check(line, instrument, outcome)
        else:
            if line.sheet not in pools:
                pools[line.sheet] = _Pool([c for c in pool if c.asset_class in set(classes)])
            key = (line.sheet, fuzzy_key(line.name))
            if key not in cache:
                if len(cache) >= MAX_FUZZY_QUERIES:
                    skipped += 1
                    outcome.matches.append(LineMatch(line.sheet, line.row, "none"))
                    continue
                cache[key] = pools[line.sheet].best(line.name, thresholds)
            match = _from_candidates(line, cache[key], thresholds, outcome)
        outcome.matches.append(match)
        if match.instrument is not None:
            if match.method != "isin":
                _isin_conflict(line, match.instrument, outcome)
            _checks(line, match.instrument, spec.sheets if spec else [], allowed, outcome)
        _currency_check(line, account_currency, outcome)
    if skipped:
        outcome.issues.append(
            Issue(
                "E-002",
                "error",
                f"This file names too many different instruments to match "
                f"(max {MAX_FUZZY_QUERIES:,} unmatched names); {skipped:,} lines were not "
                "checked. Split it into smaller files.",
            )
        )
    return outcome


def _from_candidates(
    line: Line, found: tuple[Scored, ...], thresholds: Thresholds, outcome: Outcome
) -> LineMatch:
    place = f"{line.sheet} row {line.row}"
    if found and found[0].score >= Decimal(str(thresholds.auto)):
        best = found[0]
        outcome.issues.append(
            _issue(
                "W-320",
                "warning",
                f"{place}: '{shown(line.name)}' looks like {shown(best.instrument.name)} "
                f"({best.score.normalize():f}% match). Confirm it.",
                line,
            )
        )
        return LineMatch(
            line.sheet, line.row, "suggested", "fuzzy", best.instrument, best.score, found
        )
    if found:
        outcome.issues.append(
            _issue(
                "D-321",
                "decision",
                f"{place}: '{shown(line.name)}' could be one of {len(found)} instruments. "
                "Pick one, or search.",
                line,
            )
        )
        return LineMatch(line.sheet, line.row, "candidates", candidates=found)
    outcome.issues.append(
        _issue(
            "D-322",
            "decision",
            f"{place}: no instrument found for '{shown(line.name)}'. Pick an existing one or "
            "create a new one.",
            line,
        )
    )
    return LineMatch(line.sheet, line.row, "none")


def _isin_name_check(line: Line, instrument: Candidate, outcome: Outcome) -> None:
    """D-324: the ISIN is known, but the name in the file is nothing like the instrument's."""
    if _score(line.name, instrument.name) < ISIN_NAME_FLOOR:
        outcome.issues.append(
            _issue(
                "D-324",
                "decision",
                f"{line.sheet} row {line.row}: ISIN {line.isin} belongs to "
                f"'{shown(instrument.name)}', which looks very different from "
                f"'{shown(line.name)}'. Confirm it is the same security.",
                line,
            )
        )


def _isin_conflict(line: Line, instrument: Candidate, outcome: Outcome) -> None:
    """D-324: matched by code, alias or name, but the file's ISIN is another security's."""
    if line.isin and instrument.isin and line.isin != instrument.isin:
        outcome.issues.append(
            _issue(
                "D-324",
                "decision",
                f"{line.sheet} row {line.row}: the file's ISIN {line.isin} is not the ISIN of "
                f"{shown(instrument.name)} ({instrument.isin}). Confirm it is the same "
                "security.",
                line,
            )
        )


# --- checks on the matched instrument --------------------------------------------------------


def _checks(
    line: Line,
    instrument: Candidate,
    sheets: Sequence[Sheet],
    allowed: Mapping[str, list[str]],
    outcome: Outcome,
) -> None:
    place = f"{line.sheet} row {line.row}"
    name = shown(instrument.name)
    if instrument.status == "unverified":
        outcome.issues.append(
            _issue("W-323", "warning", f"{place}: {name} has not been verified yet.", line)
        )
    elif instrument.status == "delisted":
        outcome.issues.append(
            _issue("W-323", "warning", f"{place}: {name} has been delisted.", line)
        )
    classes = allowed.get(line.sheet)
    if classes is not None and instrument.asset_class not in classes:
        label = instrument.asset_class.replace("_", " ")
        better = next(
            (s.name for s in sheets if instrument.asset_class in allowed.get(s.name, [])), None
        )
        hint = f" Did you mean the {better} sheet?" if better else ""
        outcome.issues.append(
            _issue("W-310", "warning", f"{place}: '{name}' is a {label}.{hint}", line)
        )
    # A delisted instrument is no longer on an exchange; W-323 has said so.
    if line.is_listed is False and instrument.exchange and instrument.status != "delisted":
        outcome.issues.append(
            _issue("W-311", "warning", f"{place}: {name} is listed on {instrument.exchange}.", line)
        )


def _currency_check(line: Line, account_currency: Mapping[str, str], outcome: Outcome) -> None:
    """W-312: the line's currency is not the account's."""
    if line.currency is None or line.account_code is None:
        return
    account = account_currency.get(line.account_code)
    if account is not None and account != line.currency:
        outcome.issues.append(
            _issue(
                "W-312",
                "warning",
                f"{line.sheet} row {line.row}: currency {line.currency} differs from account "
                f"currency {account}.",
                line,
            )
        )


def _issue(code: str, level: Level, message: str, line: Line) -> Issue:
    return Issue(code, level, message, sheet=line.sheet, row=line.row, column="Instrument Name")


def account_currencies(result: ReadResult) -> dict[str, str]:
    """Currency per account code, as the file's Accounts sheet gives it."""
    found: dict[str, str] = {}
    if result.spec is None:
        return found
    for sheet in result.spec.spec.sheets:
        if not (sheet.apply == "upsert_by_key" and sheet.key == ["account_code"]):
            continue
        for row in result.sheets.get(sheet.name, []):
            code = _text(row.values.get("account_code"))
            currency = _text(row.values.get("currency"))
            if code and currency and re.fullmatch(r"[A-Z]{3}", currency):
                found[code] = currency
    return found
