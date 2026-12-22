"""Client views (PLAN.md §17, M7): CREST's view on an instrument for one client.

A view is never edited in place. Changing it writes a new row and the old row points to it in
`superseded_by`; removing it archives the current row. The current view is the live row that
nothing supersedes, and there is at most one per client and instrument. The Equity sheet's
"CREST View" column sets the same views at upload commit. Every change is audited with the view
codes (not the rationale text) and moves the client's data version on.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.advisory import ClientView
from app.models.instrument import Instrument
from app.services.advisory_crud import _begin, _bump, _event, _iso, _today
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.holders import _live_client


def _invalid(message: str, field: str) -> AppError:
    return AppError(400, message, [{"code": "INVALID", "field": field}])


def _view(row: ClientView, instrument: Instrument) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "instrumentId": str(instrument.id),
        "instrumentName": instrument.name,
        "isin": instrument.isin,
        "view": row.view,
        "rationale": row.rationale,
        "effectiveFrom": row.effective_from.isoformat(),
        "supersededBy": str(row.superseded_by) if row.superseded_by else None,
        "isCurrent": row.superseded_by is None and not row.is_deleted,
        "isRemoved": row.is_deleted,
        "fromUpload": row.upload_id is not None,
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }


async def _instrument(db: AsyncSession, instrument_id: uuid.UUID) -> Instrument:
    instrument = (
        await db.execute(
            select(Instrument)
            .where(Instrument.id == instrument_id)
            .with_for_update(read=True)  # a merge of it waits until this change commits
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if instrument is None or instrument.is_deleted:
        raise _invalid("That instrument does not exist.", "instrumentId")
    if instrument.merged_into_id is not None:
        raise _invalid("That instrument was merged into another. Choose the surviving one.",
                       "instrumentId")  # fmt: skip
    return instrument


async def _current(
    db: AsyncSession, client_id: uuid.UUID, instrument_id: uuid.UUID
) -> ClientView | None:
    return (
        await db.execute(
            select(ClientView)
            .where(
                ClientView.client_id == client_id,
                ClientView.instrument_id == instrument_id,
                ClientView.is_deleted.is_(False),
                ClientView.superseded_by.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def list_views(
    db: AsyncSession, client_id: uuid.UUID, *, include_history: bool
) -> list[dict[str, Any]]:
    await _live_client(db, client_id)
    query = (
        select(ClientView, Instrument)
        .join(Instrument, Instrument.id == ClientView.instrument_id)
        .where(ClientView.client_id == client_id)
        .order_by(Instrument.name, ClientView.effective_from.desc(), ClientView.created_at.desc())
    )
    if include_history:  # earlier and removed views too
        pass
    else:
        query = query.where(ClientView.superseded_by.is_(None), ClientView.is_deleted.is_(False))
    return [_view(row, instrument) for row, instrument in (await db.execute(query)).all()]


def _audit(
    ctx: RequestInfo, auth: AuthContext, kind: str, row: ClientView, instrument: Instrument,
    before: dict[str, Any] | None, after: dict[str, Any] | None, reason: str | None,
) -> AuditEvent:  # fmt: skip
    event = _event(ctx, auth, kind, "client_view", row, before, after, reason)
    return replace(event, batch_id=row.upload_id)  # an upload's changes are found by its id


def _state(row: ClientView, instrument: Instrument) -> dict[str, Any]:
    return {
        "instrument": instrument.name[:120], "view": row.view,
        "effectiveFrom": row.effective_from.isoformat(), "hasRationale": bool(row.rationale),
    }  # fmt: skip


async def create_view(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID, *,
    instrument_id: uuid.UUID, view: str, rationale: str | None, effective_from: date | None,
) -> dict[str, Any]:  # fmt: skip
    client = await _begin(db, auth, client_id)
    instrument = await _instrument(db, instrument_id)
    day = effective_from or _today()
    if day > _today():
        raise _invalid("The date cannot be in the future.", "effectiveFrom")
    if await _current(db, client_id, instrument_id) is not None:
        raise AppError(
            409, "This client already has a view on that instrument. Replace it instead.",
            [{"code": "DUPLICATE", "field": "instrumentId"}],
        )  # fmt: skip
    row = ClientView(
        id=uuid.uuid4(), client_id=client_id, instrument_id=instrument_id, view=view,
        rationale=(rationale or "").strip() or None, effective_from=day, created_by=auth.user.id,
    )  # fmt: skip
    db.add(row)
    await db.flush()
    await db.refresh(row)
    await _bump(db, client)
    await write_audit(
        db, _audit(ctx, auth, "CREATE", row, instrument, None, _state(row, instrument), None)
    )
    await db.commit()
    return _view(row, instrument)


async def _replace(
    db: AsyncSession, auth: AuthContext, old: ClientView, *, view: str, rationale: str | None,
    day: date, upload_id: uuid.UUID | None = None,
) -> ClientView:  # fmt: skip
    """The new current row; `old` is marked superseded first (the key is deferred) so the one
    current view per client and instrument holds at every step."""
    new = ClientView(
        id=uuid.uuid4(), client_id=old.client_id, instrument_id=old.instrument_id, view=view,
        rationale=rationale, effective_from=day, upload_id=upload_id, created_by=auth.user.id,
    )  # fmt: skip
    old.superseded_by = new.id
    old.updated_at, old.updated_by = datetime.now(UTC), auth.user.id
    await db.flush()
    db.add(new)
    await db.flush()
    await db.refresh(new)
    return new


async def supersede_view(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID,
    view_id: uuid.UUID, changes: dict[str, Any], reason: str,
) -> dict[str, Any]:  # fmt: skip
    client = await _begin(db, auth, client_id)
    row = await db.get(ClientView, view_id, populate_existing=True)
    if row is None or row.is_deleted or row.client_id != client_id:
        raise AppError(404, "Not found.")
    old = await _current(db, client_id, row.instrument_id)
    if old is None or old.id != row.id:
        raise AppError(409, "This view was already replaced. Reload the page and try again.")
    instrument = await _instrument(db, old.instrument_id)
    new_view = changes.get("view") or old.view
    rationale = (
        ((changes["rationale"] or "").strip() or None) if "rationale" in changes else old.rationale
    )
    day = changes.get("effective_from") or _today()
    if day > _today():
        raise _invalid("The date cannot be in the future.", "effectiveFrom")
    if day < old.effective_from:
        raise _invalid("The new view cannot start before the one it replaces.", "effectiveFrom")
    dated = "effective_from" in changes and day != old.effective_from
    if new_view == old.view and rationale == old.rationale and not dated:
        return _view(old, instrument)  # nothing changed: no new row
    before = _state(old, instrument)
    new = await _replace(db, auth, old, view=new_view, rationale=rationale, day=day)
    await _bump(db, client)
    after = _state(new, instrument)
    await write_audit(db, _audit(ctx, auth, "UPDATE", new, instrument, before, after, reason))
    await db.commit()
    return _view(new, instrument)


async def archive_view(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID,
    view_id: uuid.UUID, reason: str,
) -> None:  # fmt: skip
    client = await _begin(db, auth, client_id)
    row = await db.get(ClientView, view_id, populate_existing=True)
    if row is None or row.is_deleted or row.client_id != client_id:
        raise AppError(404, "Not found.")
    if row.superseded_by is not None:
        raise AppError(409, "This view was replaced. Only the current view can be removed.")
    instrument = await _instrument_any(db, row.instrument_id)
    now = datetime.now(UTC)
    row.is_deleted, row.deleted_at = True, now
    row.deleted_by, row.deleted_reason = auth.user.id, reason
    await db.flush()
    await _bump(db, client)
    await write_audit(
        db, _audit(ctx, auth, "DELETE", row, instrument, _state(row, instrument), None, reason)
    )
    await db.commit()


async def _instrument_any(db: AsyncSession, instrument_id: uuid.UUID) -> Instrument:
    instrument = await db.get(Instrument, instrument_id)
    if instrument is None:
        raise AppError(404, "Not found.")
    return instrument


async def apply_upload_views(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID,
    upload_id: uuid.UUID, wanted: dict[uuid.UUID, str],
) -> dict[str, int]:  # fmt: skip
    """The Equity sheet's CREST View, one value per instrument (the caller has checked that the
    rows agree). A new view is created, a different one supersedes the current, the same one is
    left alone. The caller holds the client lock and commits."""
    made = changed = same = 0
    day = _today()
    for instrument_id, view in wanted.items():
        instrument = await _instrument_any(db, instrument_id)
        current = await _current(db, client_id, instrument_id)
        if current is not None and current.view == view:
            same += 1
            continue
        if current is None:
            row = ClientView(
                id=uuid.uuid4(), client_id=client_id, instrument_id=instrument_id, view=view,
                effective_from=day, upload_id=upload_id, created_by=auth.user.id,
            )  # fmt: skip
            db.add(row)
            await db.flush()
            await db.refresh(row)
            made += 1
            await write_audit(
                db,
                _audit(ctx, auth, "CREATE", row, instrument, None, _state(row, instrument),
                       "Equity sheet upload"),
            )  # fmt: skip
        else:
            before = _state(current, instrument)
            row = await _replace(
                db, auth, current, view=view, rationale=current.rationale,
                day=max(day, current.effective_from),
                upload_id=upload_id,
            )  # fmt: skip
            changed += 1
            await write_audit(
                db,
                _audit(ctx, auth, "UPDATE", row, instrument, before, _state(row, instrument),
                       "Equity sheet upload"),
            )  # fmt: skip
    return {"views_created": made, "views_changed": changed, "views_unchanged": same}
