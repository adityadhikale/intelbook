"""The worker's half of an upload (PLAN.md §10.2 steps 3 to 7, 13).

Reads the stored file with the template reader, finds the client, runs the duplicate and stale
checks, stores every issue and moves the upload to `review_required`. Idempotent: an upload
that is no longer `uploaded` or `processing` is left alone. Routing and the business rules that
need no instrument matching run here too (template/validate.py), then instrument matching and
the checks on what matched (template/matcher.py); the change set comes next.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone

from sqlalchemy import ColumnElement, Text, cast, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.account import Account
from app.models.client import Client
from app.models.holder import Holder
from app.models.job import Job
from app.models.product import ClientInvestment, FeeSchedule, Product
from app.models.setting import Setting
from app.models.upload import Upload, UploadChange, UploadIssue
from app.models.user import User
from app.services.audit import AuditEvent, write_audit
from app.services.change_set import SavedDecision, Stored, build_for_upload, store_change_set
from app.services.instrument_matching import match_upload
from app.services.products import by_key
from app.storage.file_store import FileStore, FileStoreUnavailableError
from app.template.changeset import ChangeSet
from app.template.reader import Issue, ReadResult, read_workbook
from app.template.spec import LoadedSpec
from app.template.validate import (
    AS_SAVED,
    FeeStarts,
    InvestmentKey,
    KnownCodes,
    Limits,
    StoredAccount,
    investment_changes,
    product_key,
    referenced_codes,
    validate,
)

logger = logging.getLogger("intelbook.uploads")
SpecLoader = Callable[[str], LoadedSpec]
MAX_FAILURE_CHARS = 500
MAX_ISSUES = 1000
IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving


def _issue(
    upload_id: uuid.UUID, issue: Issue, run_no: int = 1, level: str | None = None
) -> UploadIssue:
    return UploadIssue(
        id=uuid.uuid4(),
        upload_id=upload_id,
        run_no=run_no,
        code=issue.code,
        level=level or issue.level,
        sheet_name=issue.sheet,
        row_number=issue.row,
        column_name=issue.column,
        message=issue.message,
    )


@dataclass
class Carry:
    """What a person did in the run before, to be kept when the same file is checked again:
    the instrument decisions (by sheet and row) and the warnings acknowledged."""

    decisions: dict[tuple[str, int], SavedDecision] = field(default_factory=dict)
    ticked: set[tuple[str, str]] = field(default_factory=set)  # missing items marked (sheet, key)
    acks: dict[
        tuple[str, str | None, int | None, str | None, str],
        tuple[uuid.UUID | None, datetime | None],
    ] = field(default_factory=dict)


def issue_key(
    code: str, sheet: str | None, row: int | None, column: str | None, message: str
) -> tuple[str, str | None, int | None, str | None, str]:
    return (code, sheet, row, column, message)


async def _carry_over(
    factory: async_sessionmaker[AsyncSession], upload_id: uuid.UUID, run_no: int
) -> Carry:
    carry = Carry()
    if run_no <= 1:
        return carry
    async with factory() as db:
        # The latest earlier run that stored anything: a run that failed stored nothing, and
        # what the person did before it must not be lost.
        earlier = [
            (
                await db.execute(
                    select(func.max(model.run_no)).where(
                        model.upload_id == upload_id, model.run_no < run_no
                    )
                )
            ).scalar_one()
            for model in (UploadChange, UploadIssue)
        ]
        previous = max((r for r in earlier if r is not None), default=None)
        if previous is None:
            return carry
        changes = await db.execute(
            select(UploadChange).where(
                UploadChange.upload_id == upload_id,
                UploadChange.run_no == previous,
                UploadChange.decision.is_not(None),
                UploadChange.row_number.is_not(None),
            )
        )
        for change in changes.scalars():
            if change.row_number is not None and change.decision is not None:
                carry.decisions[(change.sheet_name, change.row_number)] = SavedDecision(
                    change.decision, change.decided_by, change.decided_at
                )
        ticks = await db.execute(
            select(UploadChange.sheet_name, UploadChange.natural_key).where(
                UploadChange.upload_id == upload_id,
                UploadChange.run_no == previous,
                UploadChange.change_type == "missing",
                UploadChange.apply_missing.is_(True),
                UploadChange.natural_key.is_not(None),
            )
        )
        carry.ticked = {(s, k) for s, k in ticks if k is not None}
        issues = await db.execute(
            select(UploadIssue).where(
                UploadIssue.upload_id == upload_id,
                UploadIssue.run_no == previous,
                UploadIssue.acknowledged_at.is_not(None),
            )
        )
        for i in issues.scalars():
            if i.code == "W-299":  # may stand for other warnings this time: ask again
                continue
            key = issue_key(i.code, i.sheet_name, i.row_number, i.column_name, i.message)
            carry.acks[key] = (i.acknowledged_by, i.acknowledged_at)
    return carry


# Only for information, and often one per line or instrument: the first to be left out.
_MINOR_WARNINGS = {"W-211", "W-308", "W-309", "W-314", "W-323"}


def _rank(i: Issue) -> int:
    """The order in which issues are kept: 0 and 1 may never be passed over by a commit."""
    if i.level == "error":
        return 0
    if i.level == "decision" or i.code == "W-320":  # a guessed instrument, to be confirmed
        return 1
    if i.level == "warning":
        if i.code.startswith("W-0"):
            return 2
        return 4 if i.code in _MINOR_WARNINGS else 3
    return 5


def capped(issues: list[Issue]) -> list[Issue]:
    """At most MAX_ISSUES are stored, so a junk file cannot fill the table: errors first, then
    decisions and suggested instruments, warnings about the whole file (W-0xx: a stale file needs
    an Admin, so it must never be left out), warnings about amounts, minor warnings and notes.
    One more says how many of which were left out. It is as serious as the worst of them: it
    blocks the commit for errors, decisions and suggestions, and is acknowledged like any other
    warning otherwise."""
    if len(issues) <= MAX_ISSUES:
        return issues
    kept = sorted(issues, key=_rank)[: MAX_ISSUES - 1]
    kept_ids = {id(i) for i in kept}
    left = [i for i in issues if id(i) not in kept_ids]
    kept = [i for i in issues if id(i) in kept_ids]
    worst = min(_rank(i) for i in left)
    count = f"{len(left):,} more"
    codes = ", ".join(f"{n:,} {code}" for code, n in Counter(i.code for i in left).most_common())
    if worst <= 1:
        kept.append(
            Issue("E-299", "error", f"{count} problems in this file are not listed: {codes}.")
        )
    elif worst <= 4:
        kept.append(
            Issue("W-299", "warning", f"{count} warnings and notes are not listed: {codes}.")
        )
    else:
        kept.append(Issue("I-299", "info", f"{count} notes are not listed: {codes}."))
    return kept


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%d-%b-%Y %H:%M UTC")


async def _identify(db: AsyncSession, result: ReadResult, extra: list[Issue]) -> Client | None:
    """§10.2 step 5: the Client ID in `_meta` and in the Client sheet must agree."""
    in_meta = result.meta.get("client_code") or None
    sheet = result.sheets.get("Client")
    in_sheet = sheet[0].values.get("client_code") if sheet else None
    if in_meta and in_sheet and in_meta != in_sheet:
        extra.append(
            Issue(
                "E-104",
                "error",
                f"Client ID in the Client sheet ({in_sheet}) does not match this file ({in_meta}).",
                sheet="Client",
            )
        )
        return None
    code = in_meta or in_sheet
    if not code:
        return None
    return (
        await db.execute(
            select(Client).where(Client.client_code == code, Client.is_deleted.is_(False))
        )
    ).scalar_one_or_none()


CLIENT_ID = re.compile(r"^CCL-[0-9]{6}$")


def _unknown_code(result: ReadResult) -> str | None:
    """The Client ID the file names, when it is a well-formed ID."""
    sheet = result.sheets.get("Client")
    code = result.meta.get("client_code") or (sheet[0].values.get("client_code") if sheet else None)
    return str(code) if code and CLIENT_ID.fullmatch(str(code)) else None


def today_in_india() -> date:
    return datetime.now(IST).date()


MAX_AGE_DAYS = 36_500  # a larger setting is a mistake, and would overflow date arithmetic
LOOKUP_CHUNK = 5_000  # codes per query: far below the driver's limit on bound parameters


async def _limits(db: AsyncSession) -> Limits:
    value = (
        await db.execute(select(Setting.value).where(Setting.key == "max_snapshot_age_days"))
    ).scalar_one_or_none()
    try:
        days = int(str(value))
    except ValueError:
        return Limits()
    return Limits(max_snapshot_age_days=min(days, MAX_AGE_DAYS)) if days > 0 else Limits()


def _chunks(codes: set[str]) -> list[list[str]]:
    ordered = sorted(codes)
    return [ordered[i : i + LOOKUP_CHUNK] for i in range(0, len(ordered), LOOKUP_CHUNK)]


async def _known_codes(db: AsyncSession, client: Client | None, result: ReadResult) -> KnownCodes:
    """Which of the codes the file mentions exist for this client, and which only elsewhere."""
    accounts, holders = referenced_codes(result)
    mine_a: dict[str, StoredAccount] = {}
    other_a: set[str] = set()
    mine_h: set[str] = set()
    other_h: set[str] = set()
    for chunk in _chunks(accounts):
        found = await db.execute(
            select(Account).where(Account.account_code.in_(chunk), Account.is_deleted.is_(False))
        )
        for a in found.scalars():
            if client is None or a.client_id != client.id:
                other_a.add(a.account_code)
                continue
            mine_a[a.account_code] = StoredAccount(
                a.account_type, a.product_id is not None, a.status, a.opened_on, a.closed_on
            )
    for chunk in _chunks(holders):
        rows = await db.execute(
            select(Holder.holder_code, Holder.client_id).where(
                Holder.holder_code.in_(chunk), Holder.is_deleted.is_(False)
            )
        )
        for code, owner in rows:
            (mine_h if client is not None and owner == client.id else other_h).add(code)
    products = await by_key(db)
    return KnownCodes(
        accounts=frozenset(mine_a),
        holders=frozenset(mine_h),
        accounts_elsewhere=frozenset(other_a),
        holders_elsewhere=frozenset(other_h),
        stored=mine_a,
        products=frozenset(products),
        closed_products=frozenset(k for k, p in products.items() if p.status == "closed"),
        fee_starts=await _fee_starts(db, client),
    )


async def _fee_starts(db: AsyncSession, client: Client | None) -> dict[InvestmentKey, FeeStarts]:
    """When the open fee terms of each of the client's investments began."""
    if client is None:
        return {}
    rows = await db.execute(
        select(
            Account.account_code, Product.name, ClientInvestment.start_date,
            FeeSchedule.fee_party, FeeSchedule.effective_from,
        )
        .join(ClientInvestment, ClientInvestment.account_id == Account.id)
        .join(Product, Product.id == ClientInvestment.product_id)
        .join(FeeSchedule, FeeSchedule.scope_id == ClientInvestment.id)
        .where(
            Account.client_id == client.id,
            Account.is_deleted.is_(False),
            ClientInvestment.is_deleted.is_(False),
            FeeSchedule.scope == "client_investment",
            FeeSchedule.effective_to.is_(None),
            FeeSchedule.is_deleted.is_(False),
        )
    )  # fmt: skip
    found: dict[InvestmentKey, dict[str, date]] = {}
    for code, product, start, party, effective in rows:
        found.setdefault((code.upper(), product_key(product), start), {})[party] = effective
    return {k: FeeStarts(v.get("product_manager"), v.get("crest")) for k, v in found.items()}


async def _checks(
    db: AsyncSession, upload: Upload, client: Client | None, result: ReadResult, extra: list[Issue]
) -> None:
    if client is None:
        return
    prior = (
        await db.execute(
            select(Upload, User)
            .join(User, User.id == Upload.uploaded_by)
            .where(
                Upload.client_id == client.id,
                Upload.file_hash == upload.file_hash,
                Upload.id != upload.id,
                Upload.status.in_(("review_required", "committing", "committed")),
            )
            .order_by(Upload.uploaded_at.desc())
            .limit(1)
        )
    ).first()
    if prior is not None:
        extra.append(
            Issue(
                "W-001",
                "warning",
                f"This exact file was uploaded on {_stamp(prior[0].uploaded_at)} by "
                f"{prior[1].full_name}.",
            )
        )
    raw = result.meta.get("data_version", "")
    if not raw.isdigit():
        extra.append(
            Issue(
                "W-002",
                "warning",
                "This file does not say when it was downloaded, so it cannot be checked for "
                "changes made since. Re-download it, or ask an Admin to override.",
            )
        )
    else:
        upload.file_data_version = int(raw)
        if int(raw) < client.data_version:
            who = ""
            if client.updated_by is not None:
                user = await db.get(User, client.updated_by)
                who = f"{user.full_name}'s " if user else ""
            when = f" at {_stamp(client.updated_at)}" if client.updated_at else ""
            extra.append(
                Issue(
                    "W-002",
                    "warning",
                    f"This file was downloaded before {who or 'an '}update{when}. "
                    "Re-download, or ask an Admin to override.",
                )
            )


async def process_upload(
    factory: async_sessionmaker[AsyncSession],
    store: FileStore,
    load_spec: SpecLoader,
    upload_id: uuid.UUID,
) -> None:
    async with factory() as db:
        upload = (
            await db.execute(select(Upload).where(Upload.id == upload_id).with_for_update())
        ).scalar_one_or_none()
        if upload is None or upload.status not in ("uploaded", "processing"):
            return
        upload.status = "processing"
        await db.commit()
        path = upload.storage_path
        run_no = upload.run_no
    try:
        carry = await _carry_over(factory, upload_id, run_no)
        data = await store.get(path)
        result = await asyncio.to_thread(read_workbook, data, load_spec)
        analysed = await _analyse(factory, result, carry)
    except FileStoreUnavailableError:
        # The file is safe, but the storage did not answer: the job is tried again. When it is
        # out of attempts, fail_abandoned() closes the upload.
        raise
    except Exception as exc:
        logger.exception("Upload could not be read", extra={"upload_id": str(upload_id)})
        await _fail(factory, upload_id, f"{type(exc).__name__}")
        return
    try:
        await _finish(factory, upload_id, result, analysed, carry)
    except Exception as exc:
        # Never leave an upload in `processing`: say it failed (nothing was committed).
        logger.exception("Upload could not be stored", extra={"upload_id": str(upload_id)})
        await _fail(factory, upload_id, type(exc).__name__)


async def fail_abandoned(factory: async_sessionmaker[AsyncSession]) -> None:
    """Close the uploads whose job has finally failed (the storage or the database stayed away,
    or the worker died), so they can be run again. The worker runs this now and then."""

    def job(*states: str) -> ColumnElement[bool]:
        return exists().where(
            Job.job_type == "process_upload",
            Job.status.in_(states),
            Job.payload["upload_id"].astext == cast(Upload.id, Text),
        )

    given_up = (
        Upload.status.in_(("uploaded", "processing")),
        job("failed"),
        ~job("queued", "running"),  # run again since
    )
    async with factory() as db:
        ids = (await db.execute(select(Upload.id).where(*given_up))).scalars().all()
    for upload_id in ids:
        # Looked at again under the lock: another worker may have closed it, and a user run it
        # again, in between.
        await _fail(factory, upload_id, "The file could not be reached", *given_up)


@dataclass
class Analysis:
    issues: list[Issue] = field(default_factory=list)
    change_set: ChangeSet = field(default_factory=ChangeSet)
    # The client's data version when the analysis began: what the review is based on.
    version: int | None = None


async def _analyse(
    factory: async_sessionmaker[AsyncSession], result: ReadResult, carry: Carry
) -> Analysis:
    """The business rules, the instrument matching and the change set. This is the slow part, so
    it runs in its own read-only session: no row of the upload is locked while it works."""
    if not result.structure_ok:
        return Analysis()
    async with factory() as db:
        client = await _identify(db, result, [])  # E-104 is reported by _finish
        client_id = client.id if client is not None else None  # match_upload ends the transaction
        version = client.data_version if client is not None else None
        known = await _known_codes(db, client, result)
        issues = validate(result, known, today_in_india(), await _limits(db))
        outcome = await match_upload(
            db, result, client, {k: v.decision for k, v in carry.decisions.items()}
        )
        change_set = await build_for_upload(db, result, client_id, outcome)
        # The review shows no line for these rows, so a question about one has no answer.
        issues.extend(
            i
            for i in outcome.issues
            if i.level != "decision" or (i.sheet, i.row) not in change_set.closed
        )
        issues.extend(change_set.issues)
        changes = [
            (r.row, r.change_type, r.changed_fields)
            for r in change_set.others
            if r.entity_type == "client_investment"
        ]
        issues.extend(investment_changes(result, known, changes))
        # The commit does not touch a row that is as IntelBook has it, so it cannot refuse it.
        as_it_is = {(r.sheet, r.row) for r in change_set.others if r.change_type == "unchanged"}
        issues = [i for i in issues if i.code not in AS_SAVED or (i.sheet, i.row) not in as_it_is]
    return Analysis(issues, change_set, version)


async def _finish(
    factory: async_sessionmaker[AsyncSession],
    upload_id: uuid.UUID,
    result: ReadResult,
    analysed: Analysis,
    carry: Carry,
) -> None:
    async with factory() as db:
        upload = (
            await db.execute(select(Upload).where(Upload.id == upload_id).with_for_update())
        ).scalar_one()
        if upload.status != "processing":
            return  # another run finished it while this one read the file
        extra: list[Issue] = []
        client = await _identify(db, result, extra) if result.structure_ok else None
        if client is not None:
            upload.client_id = client.id
            # The version the analysis read, not the one now: a commit that landed in between
            # makes the review stale, and the commit then says so.
            upload.processed_against_version = (
                analysed.version if analysed.version is not None else client.data_version
            )
        await _checks(db, upload, client, result, extra)
        extra.extend(analysed.issues)
        if client is None and result.structure_ok and result.sheets.get("Client"):
            has_errors = any(i.level == "error" for i in [*result.issues, *extra])
            new_code = None if has_errors else _unknown_code(result)
            if new_code:
                extra.append(
                    Issue(
                        "D-105",
                        "decision",
                        f"Create new client {new_code}? No client has this ID yet. If you "
                        "confirm, IntelBook creates it from the Client sheet and checks the "
                        "rest of the file against it.",
                        sheet="Client",
                    )
                )
        issues = capped([*result.issues, *extra])
        stored = (
            await store_change_set(db, upload, analysed.change_set, carry.decisions, carry.ticked)
            if client
            else Stored()
        )
        for issue in issues:
            row = _issue(upload_id, issue, upload.run_no)
            acked = carry.acks.get(
                issue_key(issue.code, issue.sheet, issue.row, issue.column, issue.message)
            )
            if acked is not None:
                row.acknowledged_by, row.acknowledged_at = acked
            row.change_id = stored.by_issue.get(id(issue))
            if row.change_id is None and issue.sheet is not None and issue.row is not None:
                row.change_id = stored.by_row.get((issue.sheet, issue.row))
            db.add(row)
        upload.template_version = result.meta.get("template_version") or None
        upload.row_count = result.row_count
        upload.error_count = sum(1 for i in issues if i.level == "error")
        upload.warning_count = sum(1 for i in issues if i.level == "warning")
        upload.status = "review_required"
        upload.processed_at = datetime.now(UTC)
        upload.data_version += 1
        await db.flush()
        await write_audit(
            db,
            AuditEvent(
                event_type="UPLOAD_PROCESSED",
                entity_type="upload",
                entity_id=upload_id,
                client_id=upload.client_id,
                user_id=upload.uploaded_by,
                after_state={
                    "rows": upload.row_count,
                    "errors": upload.error_count,
                    "warnings": upload.warning_count,
                    "template_version": upload.template_version,
                    "run": upload.run_no,
                },
            ),
        )
        await db.commit()


async def _fail(
    factory: async_sessionmaker[AsyncSession],
    upload_id: uuid.UUID,
    detail: str,
    *only_if: ColumnElement[bool],
) -> None:
    async with factory() as db:
        upload = (
            await db.execute(
                select(Upload).where(Upload.id == upload_id, *only_if).with_for_update()
            )
        ).scalar_one_or_none()
        if upload is None or upload.status not in ("uploaded", "processing"):
            return
        upload.status = "failed"
        upload.failure_detail = detail[:MAX_FAILURE_CHARS]
        upload.processed_at = datetime.now(UTC)
        upload.data_version += 1
        await db.flush()
        await write_audit(
            db,
            AuditEvent(
                event_type="UPLOAD_FAILED",
                entity_type="upload",
                entity_id=upload_id,
                user_id=upload.uploaded_by,
                after_state={"detail": upload.failure_detail},
            ),
        )
        await db.commit()
