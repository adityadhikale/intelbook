"""Snapshot versions: the timeline of an account, the lines of one version, the difference
between two versions, and restoring an old one (PLAN.md §10.5, Journey 7).

Restoring never deletes: it writes a new version as a copy of the chosen one and marks the
version that was current as superseded.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.models.user import User
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.daily_values import queue_client
from app.template.changeset import DIGITS

COMPARED = (
    "quantity", "avg_cost", "price_native", "invested_inr", "market_value_inr",
    "currency", "fx_rate", "is_advised", "unrealised_pnl_inr", "market_value_native",
    "realised_pnl_reported", "notes", "source_text",
)  # fmt: skip


def _money(value: Any) -> str | None:
    return None if value is None else format(value, "f")


def snapshot_view(s: Snapshot, who: str | None) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "accountId": str(s.account_id),
        "asOfDate": s.as_of_date.isoformat(),
        "versionNum": s.version_num,
        "status": s.status,
        "source": s.source,
        "uploadId": str(s.upload_id) if s.upload_id else None,
        "supersedesId": str(s.supersedes_id) if s.supersedes_id else None,
        "editReason": s.edit_reason,
        "investedInr": _money(s.invested_inr),
        "marketValueInr": _money(s.market_value_inr),
        "lineCount": s.line_count,
        "committedBy": who,
        "committedAt": s.committed_at.isoformat() if s.committed_at else None,
    }


async def _account(db: AsyncSession, account_id: uuid.UUID) -> Account:
    account = (
        await db.execute(
            select(Account)
            .join(Client, Client.id == Account.client_id)
            .where(
                Account.id == account_id,
                Account.is_deleted.is_(False),
                Client.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if account is None:
        raise AppError(404, "Account not found.")
    return account


async def timeline(db: AsyncSession, account_id: uuid.UUID) -> list[dict[str, Any]]:
    await _account(db, account_id)
    rows = (
        await db.execute(
            select(Snapshot, User.full_name)
            .outerjoin(User, User.id == Snapshot.committed_by)
            .where(Snapshot.account_id == account_id, Snapshot.is_deleted.is_(False))
            .order_by(Snapshot.as_of_date.desc(), Snapshot.version_num.desc())
        )
    ).all()
    return [snapshot_view(s, who) for s, who in rows]


async def _load(db: AsyncSession, snapshot_id: uuid.UUID) -> Snapshot:
    found = (
        await db.execute(
            select(Snapshot)
            .join(Account, Account.id == Snapshot.account_id)
            .join(Client, Client.id == Account.client_id)
            .where(
                Snapshot.id == snapshot_id,
                Snapshot.is_deleted.is_(False),
                Account.is_deleted.is_(False),
                Client.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if found is None:
        raise AppError(404, "Snapshot not found.")
    return found


async def _lines(db: AsyncSession, snapshot_id: uuid.UUID) -> list[tuple[HoldingLine, Instrument]]:
    rows = await db.execute(
        select(HoldingLine, Instrument)
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(HoldingLine.snapshot_id == snapshot_id, HoldingLine.is_deleted.is_(False))
        .order_by(Instrument.name, HoldingLine.source_sheet, HoldingLine.source_row, HoldingLine.id)
    )
    return [(line, instrument) for line, instrument in rows.all()]


def _line_view(line: HoldingLine, instrument: Instrument) -> dict[str, Any]:
    return {
        "id": str(line.id),
        "instrumentId": str(instrument.id),
        "instrumentName": instrument.name,
        "isin": instrument.isin,
        "assetClass": instrument.asset_class,
        "sourceSheet": line.source_sheet,
        "quantity": _money(line.quantity),
        "avgCost": _money(line.avg_cost),
        "currency": line.currency,
        "fxRate": _money(line.fx_rate),
        "investedNative": _money(line.invested_native),
        "marketValueNative": _money(line.market_value_native),
        "investedInr": _money(line.invested_inr),
        "marketValueInr": _money(line.market_value_inr),
        "unrealisedPnlInr": _money(line.unrealised_pnl_inr),
        "isAdvised": line.is_advised,
    }


async def detail(db: AsyncSession, snapshot_id: uuid.UUID) -> dict[str, Any]:
    s = await _load(db, snapshot_id)
    who = (
        await db.execute(select(User.full_name).where(User.id == s.committed_by))
    ).scalar_one_or_none()
    return {
        **snapshot_view(s, who),
        "lines": [_line_view(line, ins) for line, ins in await _lines(db, s.id)],
    }


def _keyed(rows: list[tuple[HoldingLine, Instrument]]) -> dict[tuple[uuid.UUID, int], Any]:
    seen: dict[uuid.UUID, int] = defaultdict(int)
    out: dict[tuple[uuid.UUID, int], Any] = {}
    for line, instrument in rows:
        n = seen[instrument.id]
        seen[instrument.id] += 1
        out[(instrument.id, n)] = (line, instrument)
    return out


def _fields(line: HoldingLine) -> dict[str, Any]:
    return {**(line.extra or {}), **{name: getattr(line, name) for name in COMPARED}}


def _same(x: Any, y: Any) -> bool:
    """Equal, or one decimal number kept as text in two ways (12.500 and 12.5). Text without a
    decimal point is compared as it is: a folio 007 is not 7."""
    if x == y:
        return True
    if not (isinstance(x, str) and isinstance(y, str) and ("." in x or "." in y)):
        return False
    try:
        return DIGITS.plus(Decimal(x)) == DIGITS.plus(Decimal(y))
    except InvalidOperation:
        return False


def _shown(values: dict[str, Any]) -> dict[str, Any]:
    return {
        k: (v if isinstance(v, (bool, str)) or v is None else format(v, "f"))
        for k, v in values.items()
    }


async def diff(db: AsyncSession, from_id: uuid.UUID, to_id: uuid.UUID) -> dict[str, Any]:
    a, b = await _load(db, from_id), await _load(db, to_id)
    if a.account_id != b.account_id:
        raise AppError(400, "Only versions of the same account can be compared.")
    old, new = _keyed(await _lines(db, a.id)), _keyed(await _lines(db, b.id))
    rows: list[dict[str, Any]] = []
    for key in old.keys() | new.keys():
        before, after = old.get(key), new.get(key)
        picked = after if after is not None else before
        if picked is None:
            continue
        instrument = picked[1]
        changed: list[str]
        if before is None:
            kind, changed = "added", []
        elif after is None:
            kind, changed = "removed", []
        else:
            x, y = _fields(before[0]), _fields(after[0])
            others = sorted((x.keys() | y.keys()) - set(COMPARED))  # the sheet's other columns
            changed = [n for n in (*COMPARED, *others) if not _same(x.get(n), y.get(n))]
            kind = "changed" if changed else "unchanged"
        rows.append(
            {
                "rowKey": f"{instrument.id}:{key[1]}",
                "instrumentId": str(instrument.id),
                "instrumentName": instrument.name,
                "isin": instrument.isin,
                "changeType": kind,
                "changedFields": [_camel(n) for n in changed],
                "before": _shown(_fields(before[0])) if before else None,
                "after": _shown(_fields(after[0])) if after else None,
            }
        )
    rows.sort(key=lambda r: (r["changeType"] == "unchanged", r["instrumentName"].casefold()))
    return {
        "from": snapshot_view(a, None),
        "to": snapshot_view(b, None),
        "rows": [
            {
                **{k: v for k, v in r.items() if k not in ("before", "after")},
                "before": _camel_keys(r["before"]),
                "after": _camel_keys(r["after"]),
            }
            for r in rows
        ],
    }


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(p.title() for p in rest)


def _camel_keys(values: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if values is None else {_camel(k): v for k, v in values.items()}


async def restore(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    snapshot_id: uuid.UUID,
    reason: str,
) -> dict[str, Any]:
    first = await _load(db, snapshot_id)
    account = await _account(db, first.account_id)
    client = (
        await db.execute(
            select(Client)
            .where(Client.id == account.client_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if client.is_deleted:
        raise AppError(404, "Snapshot not found.")
    # Checked again now that the client is locked: nothing may have been deleted meanwhile.
    account = await _account(db, first.account_id)
    target = (
        await db.execute(
            select(Snapshot)
            .where(Snapshot.id == snapshot_id, Snapshot.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if target is None:
        raise AppError(404, "Snapshot not found.")
    if target.status == "current":
        raise AppError(409, "This version is already the current one.")
    current = (
        await db.execute(
            select(Snapshot)
            .where(
                Snapshot.account_id == target.account_id,
                Snapshot.as_of_date == target.as_of_date,
                Snapshot.status == "current",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    highest = (
        await db.execute(
            select(func.max(Snapshot.version_num)).where(
                Snapshot.account_id == target.account_id,
                Snapshot.as_of_date == target.as_of_date,
            )
        )
    ).scalar_one()
    now = datetime.now(UTC)
    if current is not None:
        current.status = "superseded"
        await db.flush()  # one current snapshot per account and date
    restored = Snapshot(
        id=uuid.uuid4(),
        account_id=target.account_id,
        as_of_date=target.as_of_date,
        version_num=(highest or 0) + 1,
        status="current",
        source=target.source,
        upload_id=None,
        supersedes_id=current.id if current is not None else target.id,
        edit_reason=f"Restored version {target.version_num}: {reason}",
        committed_by=auth.user.id,
        committed_at=now,
        created_by=auth.user.id,
    )
    db.add(restored)
    await db.flush()
    invested: Decimal | None = None
    value = Decimal(0)
    count = 0
    for line, _ in await _lines(db, target.id):
        copy = {
            c.key: getattr(line, c.key)
            for c in HoldingLine.__table__.columns
            if c.key
            not in ("id", "snapshot_id", "created_at", "created_by", "updated_at", "updated_by")
        }
        db.add(
            HoldingLine(id=uuid.uuid4(), snapshot_id=restored.id, created_by=auth.user.id, **copy)
        )
        count += 1
        value += line.market_value_inr
        if line.invested_inr is not None:
            invested = (invested or Decimal(0)) + line.invested_inr
    restored.invested_inr, restored.market_value_inr, restored.line_count = invested, value, count
    client.data_version += 1  # a review opened before this is out of date now
    await db.flush()
    await write_audit(
        db,
        AuditEvent(
            event_type="SNAPSHOT_RESTORE",
            entity_type="snapshot",
            entity_id=restored.id,
            client_id=account.client_id,
            user_id=auth.user.id,
            session_id=auth.session.id,
            before_state={
                "restored_version": target.version_num,
                "superseded": str(current.id) if current is not None else None,
            },
            after_state={
                "version": restored.version_num,
                "as_of_date": restored.as_of_date.isoformat(),
                "account": account.account_code,
                "lines": restored.line_count,
                "market_value_inr": _money(restored.market_value_inr),
            },
            reason=reason,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )
    await queue_client(db, account.client_id)
    await db.commit()
    who = auth.user.full_name
    return snapshot_view(restored, who)
