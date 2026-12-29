"""Committing and discarding an upload (PLAN.md §10.3, §10.5, §10.7).

The commit is one transaction. It locks the client, checks that nothing changed since the
review and that every condition of the review screen is met, then writes: new instruments
(unverified), aliases for the decisions made, and one new snapshot version per account and
date. It does not delete anything: a snapshot it replaces is marked superseded. The other
sheets (Client, Holders, Accounts, Products & Fees, PMS Summary, Cash Flows), the missing
items that were ticked and the advisory sheets are applied by `upload_apply`, in the same
transaction.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security.pan import PanGuard
from app.models.account import Account
from app.models.client import Client
from app.models.holder import Holder
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument, InstrumentAlias
from app.models.upload import Upload, UploadBatch, UploadChange, UploadIssue
from app.services.audit import AuditEvent, write_audits
from app.services.auth import AuthContext, RequestInfo
from app.services.client_views import apply_upload_views
from app.services.daily_values import queue_client
from app.services.instrument_matching import ended_in
from app.services.instruments import normalise_name
from app.services.upload_apply import Applier, apply_records, apply_structure
from app.services.uploads import get_upload
from app.storage.file_store import FileStore, FileStoreError
from app.template.holdingline import CommitError, line_fields, new_instrument_fields, sector_of
from app.template.reader import Row, read_workbook
from app.template.spec import LoadedSpec, TemplateSpec

KEEP = ("added", "updated", "unchanged")  # the lines a new snapshot is made of
STALE = "W-002"
# pg_advisory_xact_lock key for commits that add instruments or spellings ("ibnames" in ASCII).
NAMES_LOCK = 0x69_62_6E_61_6D_65_73
MAX_REASON = 500


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str
    count: int = 1

    def view(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "count": self.count}


async def _count(db: AsyncSession, *where: Any) -> int:
    return int((await db.execute(select(func.count()).where(*where))).scalar_one())


async def _ticked_holders_with_accounts(db: AsyncSession, upload: Upload) -> list[str]:
    """Holders ticked as missing that still have an account (a closed one counts)."""
    ticked = (
        await db.execute(
            select(UploadChange.old_values["holder_code"].astext).where(
                UploadChange.upload_id == upload.id,
                UploadChange.run_no == upload.run_no,
                UploadChange.entity_type == "holder",
                UploadChange.change_type == "missing",
                UploadChange.apply_missing.is_(True),
            )
        )
    ).scalars()
    codes = {c.upper() for c in ticked if c}
    if not codes or upload.client_id is None:
        return []
    found = (
        await db.execute(
            select(Holder.holder_code)
            .join(Account, Account.holder_id == Holder.id)
            .where(
                Holder.client_id == upload.client_id,
                Holder.is_deleted.is_(False),
                Account.is_deleted.is_(False),
                func.upper(Holder.holder_code).in_(codes),
            )
            .distinct()
        )
    ).scalars()
    return sorted(found)


async def _unknown_accounts(db: AsyncSession, upload: Upload) -> list[str]:
    """Account codes that holdings name but nothing creates: not in IntelBook, and not added
    by the Accounts sheet of this upload."""
    named = (
        await db.execute(
            select(UploadBatch.account_code).where(
                UploadBatch.upload_id == upload.id,
                UploadBatch.run_no == upload.run_no,
                UploadBatch.account_id.is_(None),
            )
        )
    ).scalars()
    added = {
        (key or "").upper()
        for key in (
            await db.execute(
                select(UploadChange.natural_key).where(
                    UploadChange.upload_id == upload.id,
                    UploadChange.run_no == upload.run_no,
                    UploadChange.entity_type == "account",
                    UploadChange.change_type == "added",
                )
            )
        ).scalars()
    }
    return sorted({(c or "?") for c in named if (c or "").upper() not in added})


async def blockers(db: AsyncSession, upload: Upload) -> list[Blocker]:
    """Why the upload cannot be committed now (empty when it can), as the review screen
    shows them. The commit checks the same list again under the client's lock."""
    out: list[Blocker] = []
    if upload.status != "review_required":
        return [Blocker("status", "This upload is not waiting for review.")]
    if upload.client_id is None:
        return [
            Blocker(
                "client",
                "No existing client was found for this file. Decide whether to create the "
                "new client, or discard the upload.",
            )
        ]
    run = (UploadIssue.upload_id == upload.id, UploadIssue.run_no == upload.run_no)
    errors = await _count(db, *run, UploadIssue.level == "error")
    if errors:
        out.append(Blocker("errors", f"{errors} error(s) must be fixed in the file.", errors))
    decisions = await _count(db, *run, UploadIssue.level == "decision")
    if decisions:
        out.append(
            Blocker("decisions", f"{decisions} instrument decision(s) are needed.", decisions)
        )
    waiting = await _count(
        db,
        UploadChange.upload_id == upload.id,
        UploadChange.run_no == upload.run_no,
        UploadChange.decision["applied"].as_boolean().is_(False),
    )
    if waiting:
        out.append(Blocker("rerun", "Re-run the checks to apply your decisions.", waiting))
    warnings = await _count(
        db,
        *run,
        UploadIssue.level == "warning",
        UploadIssue.code != STALE,
        UploadIssue.acknowledged_at.is_(None),
    )
    if warnings:
        out.append(Blocker("warnings", f"{warnings} warning(s) are not acknowledged.", warnings))
    stale = await _count(db, *run, UploadIssue.code == STALE)
    if stale and upload.stale_override_by is None:
        out.append(Blocker("stale", "This file is out of date: re-download it, or ask an Admin."))
    with_accounts = await _ticked_holders_with_accounts(db, upload)
    if with_accounts:
        out.append(
            Blocker(
                "holder_accounts",
                "Holder(s) still have accounts, so they cannot be removed: "
                + ", ".join(with_accounts)
                + ". Untick them.",
                len(with_accounts),
            )
        )
    new_accounts = await _unknown_accounts(db, upload)
    if new_accounts:
        out.append(
            Blocker(
                "new_account",
                "Holdings for account(s) that are not in IntelBook and not on the Accounts "
                "sheet: " + ", ".join(new_accounts) + ".",
                len(new_accounts),
            )
        )
    version = (
        await db.execute(select(Client.data_version).where(Client.id == upload.client_id))
    ).scalar_one()
    if version != upload.processed_against_version:
        out.append(Blocker("changed", "Data changed since this review. Re-run the checks."))
    return out


def _event(
    kind: str,
    entity: str,
    entity_id: uuid.UUID | None,
    upload: Upload,
    ctx: RequestInfo,
    auth: AuthContext,
    after: dict[str, Any],
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=kind,
        entity_type=entity,
        entity_id=entity_id,
        client_id=upload.client_id,
        batch_id=upload.id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


async def _lock(db: AsyncSession, upload_id: uuid.UUID) -> tuple[Upload, Client]:
    """The client first, then the upload: the order every committer uses."""
    first = (await get_upload(db, upload_id)).upload
    if first.client_id is None:
        raise AppError(
            409,
            "No existing client was found for this file. Decide whether to create the "
            "new client, or discard the upload.",
        )
    client = (
        await db.execute(
            select(Client)
            .where(Client.id == first.client_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    upload = (
        await db.execute(
            select(Upload)
            .where(Upload.id == upload_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return upload, client


async def commit(
    db: AsyncSession,
    store: FileStore,
    load_spec: Callable[[str], LoadedSpec],
    ctx: RequestInfo,
    auth: AuthContext,
    upload_id: uuid.UUID,
    pans: PanGuard,
) -> Upload:
    upload, client = await _lock(db, upload_id)
    found = await blockers(db, upload)
    if found:
        raise AppError(409, found[0].message, [{"code": b.code, "count": b.count} for b in found])
    try:
        data = await store.get(upload.storage_path)
    except FileStoreError:
        raise AppError(503, "The file could not be read. Try again shortly.") from None
    result = await asyncio.to_thread(read_workbook, data, load_spec)
    if (issue := result.structure_issue) is not None:
        # Its template version stopped being accepted after the review.
        raise AppError(409, issue.message, [{"code": issue.code}])
    if result.spec is None:  # the file is not a workbook any more
        raise AppError(409, "The stored file cannot be read as the template.")
    spec = result.spec.spec
    rows: dict[tuple[str, int], Row] = {
        (sheet, r.number): r for sheet, found_rows in result.sheets.items() for r in found_rows
    }
    staged = list(
        (
            await db.execute(
                select(UploadChange)
                .where(UploadChange.upload_id == upload.id, UploadChange.run_no == upload.run_no)
                .order_by(UploadChange.sheet_name, UploadChange.row_number)
            )
        ).scalars()
    )
    changes = [c for c in staged if c.entity_type == "holding_line"]
    others = [c for c in staged if c.entity_type != "holding_line"]
    batches = list(
        (
            await db.execute(
                select(UploadBatch).where(
                    UploadBatch.upload_id == upload.id, UploadBatch.run_no == upload.run_no
                )
            )
        ).scalars()
    )
    now = datetime.now(UTC)
    try:
        applier = Applier(db, ctx, auth, pans, upload, client, rows, others, now)
        written = await _apply(
            db, ctx, auth, upload, client, rows, changes, batches, now, applier, spec
        )
    except CommitError as exc:
        raise AppError(409, str(exc)) from None
    client.data_version += 1
    upload.status = "committed"
    upload.committed_at, upload.committed_by = now, auth.user.id
    upload.data_version += 1
    await db.flush()
    applier.trail.append(
        _event("UPLOAD_COMMITTED", "upload", upload.id, upload, ctx, auth, written)
    )
    await write_audits(db, applier.trail)
    await queue_client(db, client.id)
    await db.commit()
    return upload


async def _apply(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload: Upload,
    client: Client,
    rows: dict[tuple[str, int], Row],
    changes: list[UploadChange],
    batches: list[UploadBatch],
    now: datetime,
    applier: Applier,
    spec: TemplateSpec,
) -> dict[str, Any]:
    if any((c.decision or {}).get("action") in ("create", "pick") for c in changes):
        # One at a time, so that a second commit sees the instruments and spellings the first
        # one added. Always before the audit lock, which apply_structure may take.
        await db.execute(select(func.pg_advisory_xact_lock(NAMES_LOCK)))
    wanted = {c.matched_instrument_id for c in changes if c.matched_instrument_id}
    survivors: dict[uuid.UUID, Instrument] = {}
    if wanted:
        found = (await db.execute(select(Instrument).where(Instrument.id.in_(wanted)))).scalars()
        survivors = await ended_in(db, list(found))
    new_accounts = await apply_structure(applier)
    created: dict[uuid.UUID, uuid.UUID] = {}  # change id -> new instrument id
    aliases: list[tuple[str, uuid.UUID]] = []
    made: dict[str, Instrument] = {}
    trail = applier.trail
    taken = await _taken_isins(db, changes, rows)
    for change in changes:
        if change.change_type not in KEEP:
            continue
        row = rows.get((change.sheet_name, change.row_number or 0))
        if row is None:
            raise CommitError(f"{change.sheet_name} row {change.row_number} is not in the file.")
        decision = change.decision or {}
        if decision.get("action") == "create":
            fields = new_instrument_fields(change.sheet_name, row.number, row.values)
            key = str(fields.get("isin") or normalise_name(str(fields["name"])))
            if key in made:  # the same new instrument on two rows: one instrument
                created[change.id] = made[key].id
                if not made[key].sector:
                    made[key].sector = fields.get("sector")
                continue
            if fields.get("isin") in taken:
                raise CommitError(
                    f"{change.sheet_name} row {change.row_number}: an instrument with ISIN "
                    f"{fields['isin']} now exists. Re-run the checks."
                )
            instrument = Instrument(id=uuid.uuid4(), created_by=auth.user.id, **fields)
            db.add(instrument)
            made[key] = instrument
            created[change.id] = instrument.id
            trail.append(
                _event(
                    "CREATE", "instrument", instrument.id, upload, ctx, auth,
                    {"name": instrument.name, "status": "unverified", "source": "upload"},
                )
            )  # fmt: skip
            if (name := normalise_name(instrument.name)) != "":
                aliases.append((name, instrument.id))
        elif change.matched_instrument_id is None:
            raise CommitError(f"{change.sheet_name} row {change.row_number} has no instrument.")
        elif decision.get("action") == "pick":
            target = survivors.get(change.matched_instrument_id)
            raw = str(row.values.get("instrument_name") or "")
            if target is not None and normalise_name(raw):
                aliases.append((normalise_name(raw), target.id))
    await db.flush()
    saved_aliases = await _save_aliases(db, ctx, auth, upload, aliases, trail)

    by_batch: dict[uuid.UUID, list[UploadChange]] = defaultdict(list)
    for change in changes:
        if change.batch_id is not None:
            by_batch[change.batch_id].append(change)
    columns = {s.name: {c.key for c in s.columns} for s in spec.sheets}
    known = {b.account_id for b in batches if b.account_id is not None}
    held = {
        a.id: a for a in (await db.execute(select(Account).where(Account.id.in_(known)))).scalars()
    }
    work: list[_Work] = []
    for batch in batches:
        if batch.account_id is None:  # an account this upload adds
            account = new_accounts.get((batch.account_code or "").upper())
            if account is None:
                raise CommitError(f"Account {batch.account_code} is not in IntelBook.")
        else:
            account = held.get(batch.account_id)
        if account is None or account.is_deleted or account.client_id != upload.client_id:
            raise CommitError(f"Account {batch.account_code} is not available.")
        if batch.as_of_date is None:
            raise CommitError(f"Account {batch.account_code} has no as-of date.")
        work.append(_Work(account, batch.as_of_date, by_batch.get(batch.id, [])))
    snapshots, lines_written = await _snapshots(
        db, ctx, auth, upload, work, rows, survivors, created, now, columns, trail
    )
    records = await apply_records(applier)
    views = await apply_upload_views(
        db, ctx, auth, client.id, upload.id, _wanted_views(changes, rows, survivors, created)
    )
    sectors = await _fill_sectors(db, ctx, auth, upload, changes, rows, survivors, now, trail)
    return {
        "snapshots": snapshots,
        "lines": lines_written,
        **records,
        **views,
        "instruments_created": len(created),
        "aliases_added": saved_aliases,
        "sectors_added": sectors,
        "run": upload.run_no,
    }


async def _taken_isins(
    db: AsyncSession, changes: list[UploadChange], rows: dict[tuple[str, int], Row]
) -> set[str]:
    """Which ISINs of the instruments to create are in IntelBook by now."""
    wanted: set[str] = set()
    for change in changes:
        row = rows.get((change.sheet_name, change.row_number or 0))
        if row is not None and (change.decision or {}).get("action") == "create":
            isin = new_instrument_fields(change.sheet_name, row.number, row.values).get("isin")
            if isin:
                wanted.add(str(isin))
    if not wanted:
        return set()
    found = await db.execute(
        select(Instrument.isin).where(Instrument.isin.in_(wanted), Instrument.is_deleted.is_(False))
    )
    return {isin for isin in found.scalars() if isin}


def _wanted_views(
    changes: list[UploadChange],
    rows: dict[tuple[str, int], Row],
    survivors: dict[uuid.UUID, Instrument],
    created: dict[uuid.UUID, uuid.UUID],
) -> dict[uuid.UUID, str]:
    """The Equity sheet's CREST View by instrument. Two rows (say, in two accounts) that give
    different views for one instrument cannot both be right, so the commit asks for one."""
    wanted: dict[uuid.UUID, tuple[str, int]] = {}
    for change in changes:
        if change.change_type not in KEEP or change.sheet_name != "Equity":
            continue
        row = rows.get((change.sheet_name, change.row_number or 0))
        view = row.values.get("crest_view") if row is not None else None
        if not view:
            continue
        found = created.get(change.id)
        if found is None and change.matched_instrument_id is not None:
            target = survivors.get(change.matched_instrument_id)
            found = target.id if target is not None else None
        if found is None:
            continue
        if found in wanted and wanted[found][0] != view:
            raise CommitError(
                f"Equity rows {wanted[found][1]} and {change.row_number} give different CREST "
                "Views for the same instrument. Make them the same and upload again."
            )
        wanted.setdefault(found, (str(view), change.row_number or 0))
    return {k: v[0] for k, v in wanted.items()}


async def _fill_sectors(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload: Upload,
    changes: list[UploadChange],
    rows: dict[tuple[str, int], Row],
    survivors: dict[uuid.UUID, Instrument],
    now: datetime,
    trail: list[AuditEvent],
) -> int:
    """The Sector column is stored on an instrument that has none (PLAN.md §9.3), never over
    one: the instrument is shared by every client. The first row that gives one is used.

    It never waits for an instrument. The commit holds the client and maybe the audit lock,
    so waiting for someone who holds the instrument and needs one of those would block both. An
    instrument being changed at that very moment is left as it is; a later upload fills it."""
    wanted: dict[uuid.UUID, str] = {}
    for change in changes:
        if change.change_type not in KEEP or change.matched_instrument_id is None:
            continue
        target = survivors.get(change.matched_instrument_id)
        row = rows.get((change.sheet_name, change.row_number or 0))
        if row is None or target is None or target.sector or target.id in wanted:
            continue
        if sector := sector_of(change.sheet_name, row.number, row.values):
            wanted[target.id] = sector
    if not wanted:
        return 0
    free = (
        await db.execute(
            select(Instrument.id)
            .where(
                Instrument.id.in_(wanted),
                func.coalesce(Instrument.sector, "") == "",
                Instrument.status != "merged",
                Instrument.is_deleted.is_(False),
            )
            .with_for_update(skip_locked=True, key_share=True)
        )
    ).scalars()
    by_sector: dict[str, list[uuid.UUID]] = defaultdict(list)
    for instrument_id in free:
        by_sector[wanted[instrument_id]].append(instrument_id)
    filled = 0
    for sector, ids in by_sector.items():
        await db.execute(
            update(Instrument)
            .where(Instrument.id.in_(ids))
            .values(
                sector=sector,
                data_version=Instrument.data_version + 1,
                updated_at=now,
                updated_by=auth.user.id,
            )
            .execution_options(synchronize_session=False)
        )
        trail.extend(
            _event(
                "UPDATE", "instrument", instrument_id, upload, ctx, auth,
                {"sector": sector, "source": "upload"},
            )
            for instrument_id in ids
        )  # fmt: skip
        filled += len(ids)
    return filled


async def _save_aliases(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload: Upload,
    wanted: list[tuple[str, uuid.UUID]],
    trail: list[AuditEvent],
) -> int:
    """An alias for each decision, so the same spelling matches next time. A spelling that
    already belongs to an instrument is left as it is."""
    added = 0
    if not wanted:
        return 0
    seen = set(
        (
            await db.execute(
                select(InstrumentAlias.alias_normalised).where(
                    InstrumentAlias.alias_normalised.in_({text for text, _ in wanted}),
                    InstrumentAlias.alias_type == "name",
                    InstrumentAlias.is_deleted.is_(False),
                )
            )
        ).scalars()
    )
    for text, instrument_id in wanted:
        if text in seen:
            continue
        seen.add(text)
        alias = InstrumentAlias(
            id=uuid.uuid4(),
            instrument_id=instrument_id,
            alias_normalised=text,
            alias_type="name",
            confirmed_by=auth.user.id,
            created_by=auth.user.id,
        )
        db.add(alias)
        trail.append(
            _event(
                "ALIAS_ADD", "instrument_alias", alias.id, upload, ctx, auth,
                {"instrument_id": str(instrument_id), "alias": text},
            )
        )  # fmt: skip
        added += 1
    await db.flush()
    return added


CHUNK = 5_000  # ids per query: far below the driver's limit on bound parameters


@dataclass(frozen=True)
class _Work:
    """One account on one date, with its staged lines."""

    account: Account
    as_of: date
    changes: list[UploadChange]


async def _extras(
    db: AsyncSession, work: list[_Work], current: dict[tuple[uuid.UUID, date], Snapshot]
) -> dict[uuid.UUID, tuple[str | None, dict[str, Any]]]:
    """The sheet and the `extra` values of the lines these changes replace: only in the snapshot
    of the same date, as a figure of an earlier date must not be shown as this one's."""
    snapshot_of = {
        c.target_id: current[(w.account.id, w.as_of)].id
        for w in work
        if (w.account.id, w.as_of) in current
        for c in w.changes
        if c.change_type in KEEP and c.target_id is not None
    }
    ids = list(snapshot_of)
    found: dict[uuid.UUID, tuple[str | None, dict[str, Any]]] = {}
    for start in range(0, len(ids), CHUNK):
        rows = await db.execute(
            select(
                HoldingLine.id, HoldingLine.snapshot_id, HoldingLine.source_sheet, HoldingLine.extra
            ).where(HoldingLine.id.in_(ids[start : start + CHUNK]), HoldingLine.extra.is_not(None))
        )
        for line_id, snapshot_id, sheet, extra in rows:
            if snapshot_of[line_id] == snapshot_id:
                found[line_id] = (sheet, dict(extra or {}))
    return found


async def _snapshots(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload: Upload,
    batches: list[_Work],
    rows: dict[tuple[str, int], Row],
    survivors: dict[uuid.UUID, Instrument],
    created: dict[uuid.UUID, uuid.UUID],
    now: datetime,
    columns: Mapping[str, set[str]],
    trail: list[AuditEvent],
) -> tuple[int, int]:
    """Each account on each date: a new version when something changed, version 1 when the date
    is new. Returns the number of snapshots and of lines written. What is stored is read once
    for all of them (the client's lock keeps it still), not account by account."""
    these = (
        Snapshot.account_id.in_({w.account.id for w in batches}),
        Snapshot.as_of_date.in_({w.as_of for w in batches}),
    )
    current = {
        (s.account_id, s.as_of_date): s
        for s in (
            await db.execute(select(Snapshot).where(*these, Snapshot.status == "current"))
        ).scalars()
    }
    highest: dict[tuple[uuid.UUID, date], int] = {
        (account_id, as_of): top
        for account_id, as_of, top in await db.execute(
            select(Snapshot.account_id, Snapshot.as_of_date, func.max(Snapshot.version_num))
            .where(*these)
            .group_by(Snapshot.account_id, Snapshot.as_of_date)
        )
    }
    work = []
    for w in batches:
        old = current.get((w.account.id, w.as_of))
        if old is not None and all(c.change_type == "unchanged" for c in w.changes):
            continue  # nothing to write
        work.append(w)
        if old is not None:
            old.status = "superseded"
    before = await _extras(db, work, current)
    await db.flush()  # one current snapshot per account and date
    lines: list[HoldingLine] = []
    for w in work:
        lines += _snapshot(
            db, ctx, auth, upload, w, current.get((w.account.id, w.as_of)),
            highest.get((w.account.id, w.as_of), 0) + 1, before, rows, survivors, created, now,
            columns, trail,
        )  # fmt: skip
    await db.flush()  # the snapshots first: their lines refer to them
    db.add_all(lines)
    await db.flush()
    return len(work), len(lines)


def _snapshot(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload: Upload,
    work: _Work,
    old: Snapshot | None,
    version: int,
    before: dict[uuid.UUID, tuple[str | None, dict[str, Any]]],
    rows: dict[tuple[str, int], Row],
    survivors: dict[uuid.UUID, Instrument],
    created: dict[uuid.UUID, uuid.UUID],
    now: datetime,
    columns: Mapping[str, set[str]],
    trail: list[AuditEvent],
) -> list[HoldingLine]:
    """Add one snapshot to the session and return its lines, not added yet."""
    account = work.account
    snapshot = Snapshot(
        id=uuid.uuid4(),
        account_id=account.id,
        as_of_date=work.as_of,
        version_num=version,
        status="current",
        source="template",
        upload_id=upload.id,
        supersedes_id=old.id if old is not None else None,
        committed_by=auth.user.id,
        committed_at=now,
        created_by=auth.user.id,
    )
    db.add(snapshot)
    invested: Decimal | None = None
    value = Decimal(0)
    lines: list[HoldingLine] = []
    for change in work.changes:
        if change.change_type not in KEEP:
            continue
        row = rows[(change.sheet_name, change.row_number or 0)]
        instrument_id = created.get(change.id)
        if instrument_id is None:
            target = survivors.get(change.matched_instrument_id or uuid.UUID(int=0))
            if target is None:
                raise CommitError(
                    f"{change.sheet_name} row {change.row_number}: the instrument is no longer "
                    "available. Re-run the checks."
                )
            instrument_id = target.id
        fields = line_fields(change.sheet_name, row.number, row.values, account.is_advised)
        sheet, held = before.get(change.target_id or uuid.UUID(int=0), (None, {}))
        if sheet == change.sheet_name:
            # A column this file's template does not have is not blank: its value stays.
            known = columns.get(change.sheet_name, set())
            kept = {k: v for k, v in held.items() if k not in known}
            fields["extra"] = {**kept, **(fields["extra"] or {})} or None
        lines.append(
            HoldingLine(
                id=uuid.uuid4(),
                snapshot_id=snapshot.id,
                instrument_id=instrument_id,
                match_method=change.match_method,
                match_score=change.match_score,
                created_by=auth.user.id,
                **fields,
            )
        )
        if fields["invested_inr"] is not None:
            invested = (invested or Decimal(0)) + fields["invested_inr"]
        value += fields["market_value_inr"]
    snapshot.invested_inr, snapshot.market_value_inr = invested, value
    snapshot.line_count = len(lines)
    trail.append(
        _event(
            "CREATE", "snapshot", snapshot.id, upload, ctx, auth,
            {
                "account": account.account_code,
                "as_of_date": work.as_of.isoformat(),
                "version": version,
                "supersedes": str(old.id) if old is not None else None,
                "lines": len(lines),
                "invested_inr": format(invested, "f") if invested is not None else None,
                "market_value_inr": format(value, "f"),
            },
        )
    )  # fmt: skip
    return lines


async def discard(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload_id: uuid.UUID,
    reason: str | None,
) -> Upload:
    """Throw the upload away: nothing it staged is applied. Kept for the record."""
    await get_upload(db, upload_id)
    upload = (
        await db.execute(
            select(Upload)
            .where(Upload.id == upload_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if upload.status not in ("review_required", "failed"):
        raise AppError(409, "This upload cannot be discarded now.")
    why = (reason or "").strip() or None
    if why is not None and len(why) > MAX_REASON:
        raise AppError(422, f"Keep the reason under {MAX_REASON} characters.")
    upload.status = "discarded"
    upload.discarded_at, upload.discarded_by, upload.discard_reason = (
        datetime.now(UTC), auth.user.id, why,
    )  # fmt: skip
    upload.data_version += 1
    await write_audits(
        db, [_event("UPLOAD_DISCARDED", "upload", upload.id, upload, ctx, auth, {}, reason=why)]
    )
    await db.commit()
    return upload
