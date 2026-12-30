"""Firm views (PLAN.md §17, M7): CREST's view on an instrument, shared by every client.

They are kept as client views are: a change writes a new row and the old one points to it in
`superseded_by`; the current view is the live row that nothing supersedes, at most one per
instrument. A view past its last day is still listed, marked expired, and no longer counts. A
client's own view replaces the firm view for that client. Changes are audited without the
rationale text.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.aggregate import BALANCE_CLASSES
from app.core.errors import AppError
from app.models.advisory import ClientView, FirmView
from app.models.instrument import Instrument
from app.models.market import Price
from app.models.user import User
from app.services import portfolio
from app.services.advisory_crud import _iso, _today
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.client_views import _instrument, _instrument_any, _invalid
from app.services.clients import _lock_user
from app.services.prices import merges, survivor

PRICE_LIMIT = Decimal(10) ** 12
MAX_TAGS, TAG_LENGTH = 10, 40
FIELDS = (
    "view", "conviction", "target_price", "rationale", "tags", "effective_from", "expires_on",
)  # fmt: skip


def _tags(values: Collection[str] | None) -> list[str]:
    """Trimmed, without blanks or repeats (in any case), in the order given."""
    out: dict[str, str] = {}
    for value in values or ():
        tag = " ".join(value.split())
        if len(tag) > TAG_LENGTH:
            raise _invalid(f"A tag may have at most {TAG_LENGTH} characters.", "tags")
        if tag:
            out.setdefault(tag.casefold(), tag)
    if len(out) > MAX_TAGS:
        raise _invalid(f"Give at most {MAX_TAGS} tags.", "tags")
    return list(out.values())


def _checked(values: dict[str, Any]) -> dict[str, Any]:
    out = dict(values)
    out["rationale"] = (out.get("rationale") or "").strip() or None
    out["tags"] = _tags(out.get("tags"))
    price = out.get("target_price")
    if price is not None:
        price = price.quantize(Decimal("0.0001"))
        if not Decimal(0) < price < PRICE_LIMIT:
            raise _invalid("The target price must be more than zero.", "targetPrice")
        out["target_price"] = price
    if out["effective_from"] > _today():
        raise _invalid("The date cannot be in the future.", "effectiveFrom")
    if out.get("expires_on") is not None and out["expires_on"] < out["effective_from"]:
        raise _invalid("The last day cannot be before the start.", "expiresOn")
    return out


def _expired(row: FirmView, day: date) -> bool:
    return row.expires_on is not None and row.expires_on < day


def _view(
    row: FirmView, instrument: Instrument, day: date, price: Price | None = None,
    author: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    current = row.superseded_by is None and not row.is_deleted
    return {
        "id": str(row.id),
        "instrumentId": str(instrument.id),
        "instrumentName": instrument.name,
        "isin": instrument.isin,
        "assetClass": instrument.asset_class,
        "sector": instrument.crest_sector or instrument.sector,
        "currency": instrument.currency,
        "view": row.view,
        "conviction": row.conviction,
        "targetPrice": None if row.target_price is None else format(row.target_price, "f"),
        "latestPrice": None if price is None else format(price.close, "f"),
        "latestPriceDate": None if price is None else price.price_date.isoformat(),
        "rationale": row.rationale,
        "tags": list(row.tags),
        "effectiveFrom": row.effective_from.isoformat(),
        "expiresOn": _iso(row.expires_on),
        "supersededBy": _iso(row.superseded_by),
        "isCurrent": current,
        "isExpired": current and _expired(row, day),
        "isRemoved": row.is_deleted,
        "createdAt": _iso(row.created_at),
        "createdByName": author,
    }


def _state(row: FirmView, instrument: Instrument) -> dict[str, Any]:
    return {
        "instrument": instrument.name[:120], "view": row.view, "conviction": row.conviction,
        "targetPrice": None if row.target_price is None else format(row.target_price, "f"),
        "effectiveFrom": row.effective_from.isoformat(), "expiresOn": _iso(row.expires_on),
        "tags": list(row.tags), "hasRationale": bool(row.rationale),
    }  # fmt: skip


def _event(
    ctx: RequestInfo, auth: AuthContext, kind: str, row: FirmView,
    before: dict[str, Any] | None, after: dict[str, Any] | None, reason: str | None,
) -> AuditEvent:  # fmt: skip
    return AuditEvent(
        event_type=kind, entity_type="firm_view", entity_id=row.id, user_id=auth.user.id,
        session_id=auth.session.id, before_state=before, after_state=after, reason=reason,
        ip_address=ctx.ip_address, user_agent=ctx.user_agent, request_id=ctx.request_id,
    )  # fmt: skip


async def _latest_prices(
    db: AsyncSession, instruments: Collection[Instrument]
) -> dict[uuid.UUID, Price]:
    """The newest close of each, or of one that was merged into it. AMFI's value of an
    exchange-traded fund is not its price."""
    merged = await merges(db)
    heirs = {i.id: i.id for i in instruments}
    heirs |= {key: heir for key in merged if (heir := survivor(key, merged)) in heirs}
    classes = {i.id: i.asset_class for i in instruments}
    funds = [key for key, heir in heirs.items() if classes[heir] == "mutual_fund"]
    rows = await db.execute(
        select(Price)
        .where(
            Price.instrument_id.in_(list(heirs)),
            or_(Price.source != "amfi", Price.instrument_id.in_(funds)),
        )
        .ext(distinct_on(Price.instrument_id))
        # A day may have several: NSE counts first, then BSE (§13).
        .order_by(
            Price.instrument_id,
            Price.price_date.desc(),
            (Price.source == "nse").desc(),
            Price.source,
        )
    )
    out: dict[uuid.UUID, Price] = {}
    for p in sorted(rows.scalars(), key=lambda p: (p.price_date, p.instrument_id in classes)):
        out[heirs[p.instrument_id]] = p  # the newest; its own before a merged one's
    return out


async def list_views(
    db: AsyncSession, *, include_history: bool = False, instrument_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """Current views, newest change first; with the earlier and removed ones on request."""
    query = (
        select(FirmView, Instrument, User.full_name)
        .join(Instrument, Instrument.id == FirmView.instrument_id)
        .outerjoin(User, User.id == FirmView.created_by)
        .order_by(FirmView.created_at.desc(), FirmView.id)
    )
    if not include_history:
        query = query.where(FirmView.superseded_by.is_(None), FirmView.is_deleted.is_(False))
    if instrument_id is not None:
        query = query.where(FirmView.instrument_id == instrument_id)
    rows = (await db.execute(query)).tuples().all()
    prices = await _latest_prices(db, {i.id: i for _, i, _ in rows}.values())
    day = _today()
    return [_view(row, i, day, prices.get(i.id), author) for row, i, author in rows]


async def _current(db: AsyncSession, instrument_id: uuid.UUID) -> FirmView | None:
    return (
        await db.execute(
            select(FirmView)
            .where(
                FirmView.instrument_id == instrument_id,
                FirmView.is_deleted.is_(False),
                FirmView.superseded_by.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _shown(
    db: AsyncSession, auth: AuthContext, row: FirmView, instrument: Instrument
) -> dict[str, Any]:
    prices = await _latest_prices(db, [instrument])
    author = (
        auth.user.full_name
        if row.created_by == auth.user.id
        else await db.scalar(select(User.full_name).where(User.id == row.created_by))
    )
    return _view(row, instrument, _today(), prices.get(instrument.id), author)


async def _lock(db: AsyncSession, instrument_id: uuid.UUID) -> None:
    """One change of an instrument's firm view at a time: there may be no row to lock yet."""
    await db.execute(select(Instrument.id).where(Instrument.id == instrument_id).with_for_update())


async def create_view(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, instrument_id: uuid.UUID,
    values: dict[str, Any],
) -> dict[str, Any]:  # fmt: skip
    values = _checked({**values, "effective_from": values.get("effective_from") or _today()})
    await _lock_user(db, auth.user.id)
    await _lock(db, instrument_id)
    instrument = await _instrument(db, instrument_id)
    if await _current(db, instrument_id) is not None:
        raise AppError(
            409, "There is already a firm view on that instrument. Replace it instead.",
            [{"code": "DUPLICATE", "field": "instrumentId"}],
        )  # fmt: skip
    row = FirmView(id=uuid.uuid4(), instrument_id=instrument_id, created_by=auth.user.id, **values)
    db.add(row)
    await db.flush()
    await db.refresh(row)
    await write_audit(db, _event(ctx, auth, "CREATE", row, None, _state(row, instrument), None))
    await db.commit()
    return await _shown(db, auth, row, instrument)


async def supersede_view(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, view_id: uuid.UUID,
    changes: dict[str, Any], reason: str,
) -> dict[str, Any]:  # fmt: skip
    """The new current view: the fields sent, and the others as they were. It starts today
    unless a date is given."""
    await _lock_user(db, auth.user.id)
    row = await db.get(FirmView, view_id, populate_existing=True)
    if row is None or row.is_deleted:
        raise AppError(404, "Not found.")
    await _lock(db, row.instrument_id)
    old = await _current(db, row.instrument_id)
    if old is None or old.id != view_id:
        raise AppError(409, "This view was already replaced. Reload the page and try again.")
    instrument = await _instrument(db, old.instrument_id)
    held = {name: getattr(old, name) for name in FIELDS}
    day = changes.get("effective_from") or _today()
    values = _checked({**held, **changes, "effective_from": day})
    if day < old.effective_from:
        raise _invalid("The new view cannot start before the one it replaces.", "effectiveFrom")
    # The start day alone is a change only when it was asked for.
    same = {k: v for k, v in values.items() if k != "effective_from"} == {
        k: v for k, v in held.items() if k != "effective_from"
    }
    if same and (changes.get("effective_from") in (None, old.effective_from)):
        return await _shown(db, auth, old, instrument)
    before = _state(old, instrument)
    new = FirmView(
        id=uuid.uuid4(), instrument_id=old.instrument_id, created_by=auth.user.id, **values
    )
    # Superseded first (the key is deferred), so there is one current view at every step.
    old.superseded_by = new.id
    old.updated_at, old.updated_by = datetime.now(UTC), auth.user.id
    await db.flush()
    db.add(new)
    await db.flush()
    await db.refresh(new)
    await write_audit(db, _event(ctx, auth, "UPDATE", new, before, _state(new, instrument), reason))
    await db.commit()
    return await _shown(db, auth, new, instrument)


async def archive_view(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, view_id: uuid.UUID, reason: str
) -> None:
    await _lock_user(db, auth.user.id)
    row = await db.get(FirmView, view_id, populate_existing=True)
    if row is None or row.is_deleted:
        raise AppError(404, "Not found.")
    await _lock(db, row.instrument_id)
    current = await _current(db, row.instrument_id)
    if current is None or current.id != view_id:
        raise AppError(409, "This view was replaced. Only the current view can be removed.")
    instrument = await _instrument_any(db, row.instrument_id)
    row.is_deleted, row.deleted_at = True, datetime.now(UTC)
    row.deleted_by, row.deleted_reason = auth.user.id, reason
    await db.flush()
    await write_audit(db, _event(ctx, auth, "DELETE", row, _state(row, instrument), None, reason))
    await db.commit()


# --- What counts for one client ------------------------------------------------------------


async def effective_views(db: AsyncSession, client_id: uuid.UUID) -> list[dict[str, Any]]:
    """The view that counts for each instrument the client holds or has a view on: its own one,
    else the firm's one while it has not expired. Instruments without a view are listed too."""
    book = await portfolio.load(db, client_id, None)
    merged = await merges(db)
    value: dict[uuid.UUID, Decimal] = {}
    for line in book.lines:
        if line.asset_class not in BALANCE_CLASSES:
            key = survivor(line.instrument_id, merged)
            value[key] = value.get(key, Decimal(0)) + line.value
    own = {
        v.instrument_id: v
        for v in (
            await db.execute(
                select(ClientView).where(
                    ClientView.client_id == client_id,
                    ClientView.is_deleted.is_(False),
                    ClientView.superseded_by.is_(None),
                )
            )
        ).scalars()
    }
    ids = set(value) | set(own)
    instruments = {
        i.id: i
        for i in (await db.execute(select(Instrument).where(Instrument.id.in_(ids)))).scalars()
    }
    day = _today()
    firm = {
        v.instrument_id: v
        for v in (
            await db.execute(
                select(FirmView).where(
                    FirmView.instrument_id.in_(ids),
                    FirmView.is_deleted.is_(False),
                    FirmView.superseded_by.is_(None),
                )
            )
        ).scalars()
    }
    out = []
    for key, instrument in instruments.items():
        mine, shared = own.get(key), firm.get(key)
        counts = shared is not None and not _expired(shared, day)
        source = "client" if mine is not None else "firm" if counts else None
        chosen = mine if mine is not None else shared if counts else None
        out.append(
            {
                "instrumentId": str(key),
                "instrumentName": instrument.name,
                "isin": instrument.isin,
                "assetClass": instrument.asset_class,
                "heldValue": portfolio._num(value[key]) if key in value else None,
                "view": chosen.view if chosen else None,
                "source": source,
                "effectiveFrom": chosen.effective_from.isoformat() if chosen else None,
                "rationale": chosen.rationale if chosen else None,
                "clientView": mine.view if mine else None,
                "firmView": shared.view if shared else None,
                "firmConviction": shared.conviction if shared else None,
                "firmViewExpired": shared is not None and not counts,
                "differs": mine is not None
                and shared is not None
                and counts
                and mine.view != shared.view,
            }
        )
    out.sort(key=lambda r: str(r["instrumentName"]).casefold())
    return out
