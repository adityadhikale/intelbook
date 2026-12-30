"""The instrument master (PLAN.md M6, §17.2): search, create, edit, verify, aliases, merge.

Read: every role. Create, edit, verify, aliases and merge: Admin. Every change is audited in the
same transaction and moves the instrument's data_version on (If-Match, §17.1).

Matching an uploaded line to an instrument (§10.6) will use `find_exact` and `resolve` from here:
exact ISIN, then exact NSE symbol, BSE code, AMFI code or ticker, then exact normalised alias.
`resolve` follows the merge chain, so a holding that still points at a merged instrument reads
as the instrument it was merged into.

Lock order: the editor (user), then instruments FOR UPDATE in id order (a merge locks two).
"""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.advisory import ClientView, FirmView
from app.models.client import Client
from app.models.instrument import Instrument, InstrumentAlias
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import _constraint, _escape_like, _lock_user
from app.services.daily_values import queue_holders_of

logger = logging.getLogger("intelbook.instruments")

EDITABLE = (
    "isin", "name", "short_name", "asset_class", "sub_class", "nse_symbol", "bse_code",
    "amfi_code", "ticker", "exchange", "country", "currency", "sector", "crest_sector",
    "mf_category", "fund_house", "plan", "option", "expense_ratio", "status",
)  # fmt: skip
REQUIRED = frozenset({"name", "asset_class", "country", "currency", "status"})
UPPER = frozenset({"isin", "country", "currency", "nse_symbol", "bse_code", "ticker"})
API_FIELD = {
    "short_name": "shortName", "asset_class": "assetClass", "sub_class": "subClass",
    "nse_symbol": "nseSymbol", "bse_code": "bseCode", "amfi_code": "amfiCode",
    "crest_sector": "crestSector", "mf_category": "mfCategory", "fund_house": "fundHouse",
    "expense_ratio": "expenseRatio",
}  # fmt: skip
ISIN_CONSTRAINT = "uq_ib_instruments_isin"
ALIAS_CONSTRAINT = "uq_ib_instrument_aliases_alias_live"
MAX_CHAIN = 10
SORTS = {"name": Instrument.name, "asset_class": Instrument.asset_class}


def _now() -> datetime:
    return datetime.now(UTC)


def invalid(message: str, name: str, code: str = "INVALID") -> AppError:
    return AppError(400, message, [{"code": code, "field": API_FIELD.get(name, name)}])


def normalise_name(value: str) -> str:
    """How names and symbols are compared: NFKC, lower case, "&" as "and", punctuation gone,
    spaces collapsed. "HDFC Bank Ltd." and "hdfc  bank ltd" are the same alias."""
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE).replace("_", " ")
    return " ".join(text.split())


def instrument_summary(i: Instrument) -> dict[str, Any]:
    return {
        "isin": i.isin,
        "name": i.name,
        "short_name": i.short_name,
        "asset_class": i.asset_class,
        "sub_class": i.sub_class,
        "nse_symbol": i.nse_symbol,
        "bse_code": i.bse_code,
        "amfi_code": i.amfi_code,
        "ticker": i.ticker,
        "exchange": i.exchange,
        "country": i.country,
        "currency": i.currency,
        "sector": i.sector,
        "crest_sector": i.crest_sector,
        "mf_category": i.mf_category,
        "fund_house": i.fund_house,
        "plan": i.plan,
        "option": i.option,
        "expense_ratio": i.expense_ratio,
        "status": i.status,
        "merged_into_id": str(i.merged_into_id) if i.merged_into_id else None,
        "source": i.source,
        "data_version": i.data_version,
    }


def _event(
    ctx: RequestInfo,
    auth: AuthContext,
    event_type: str,
    entity_type: str,
    entity_id: uuid.UUID,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        before_state=before,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def _duplicate_isin(isin: str) -> AppError:
    return AppError(
        409,
        f"An instrument with ISIN {isin} already exists.",
        [{"code": "DUPLICATE", "field": "isin"}],
    )


@dataclass(frozen=True)
class InstrumentPage:
    rows: list[Instrument]
    total: int


async def list_instruments(
    db: AsyncSession,
    *,
    q: str | None,
    status: str | None,
    asset_class: str | None,
    page: int,
    page_size: int,
) -> InstrumentPage:
    """Search by name, ISIN, symbol or code. Merged instruments show only when asked for."""
    query = select(Instrument).where(Instrument.is_deleted.is_(False))
    if status:
        query = query.where(Instrument.status == status)
    else:
        query = query.where(Instrument.status != "merged")
    if asset_class:
        query = query.where(Instrument.asset_class == asset_class)
    if q and q.strip():
        text = q.strip()
        pattern = f"%{_escape_like(text)}%"
        alias_hit = (
            select(InstrumentAlias.instrument_id)
            .where(
                InstrumentAlias.is_deleted.is_(False),
                InstrumentAlias.alias_normalised.like(
                    f"%{_escape_like(normalise_name(text))}%", escape="\\"
                ),
            )
            .scalar_subquery()
        )
        query = query.where(
            or_(
                Instrument.name.ilike(pattern, escape="\\"),
                Instrument.isin == text.upper(),
                Instrument.nse_symbol.ilike(pattern, escape="\\"),
                Instrument.bse_code == text,
                Instrument.amfi_code == text,
                Instrument.ticker.ilike(pattern, escape="\\"),
                Instrument.id.in_(alias_hit),
            )
        )
    total = (
        await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))
    ).scalar_one()
    rows = (
        await db.execute(
            query.order_by(Instrument.name.asc(), Instrument.id.asc())
            .limit(page_size)
            .offset((page - 1) * page_size)
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return InstrumentPage(list(rows), int(total))


async def get_instrument(
    db: AsyncSession, instrument_id: uuid.UUID, *, lock: bool = False
) -> Instrument:
    query = select(Instrument).where(
        Instrument.id == instrument_id, Instrument.is_deleted.is_(False)
    )
    if lock:
        query = query.with_for_update()
    row = (await db.execute(query.execution_options(populate_existing=True))).scalar_one_or_none()
    if row is None:
        raise AppError(404, "Instrument not found.")
    return row


async def list_aliases(db: AsyncSession, instrument_id: uuid.UUID) -> list[InstrumentAlias]:
    rows = await db.execute(
        select(InstrumentAlias)
        .where(
            InstrumentAlias.instrument_id == instrument_id, InstrumentAlias.is_deleted.is_(False)
        )
        .order_by(InstrumentAlias.alias_type, InstrumentAlias.alias_normalised)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def resolve(db: AsyncSession, instrument_id: uuid.UUID) -> Instrument:
    """The instrument itself, or the one it was merged into (following the chain)."""
    current = await get_instrument(db, instrument_id)
    for _ in range(MAX_CHAIN):
        if current.merged_into_id is None:
            return current
        current = await get_instrument(db, current.merged_into_id)
    raise AppError(500, "The merge chain of this instrument is too long.")


async def find_exact(db: AsyncSession, text: str) -> Instrument | None:
    """Exact ISIN, then exact NSE symbol, BSE code, AMFI code or ticker, then exact alias."""
    key = text.strip()
    if not key:
        return None
    # Merged instruments match too: a line carrying a merged one's ISIN or code finds the
    # instrument it was merged into. A live one is preferred.
    live = (Instrument.is_deleted.is_(False),)
    order = (Instrument.status == "merged", Instrument.id)
    for column in (Instrument.isin, Instrument.nse_symbol, Instrument.ticker):
        hit = (
            await db.execute(
                select(Instrument).where(*live, column == key.upper()).order_by(*order).limit(1)
            )
        ).scalar_one_or_none()
        if hit is not None:
            return await resolve(db, hit.id)
    for column in (Instrument.bse_code, Instrument.amfi_code):
        hit = (
            await db.execute(
                select(Instrument).where(*live, column == key).order_by(*order).limit(1)
            )
        ).scalar_one_or_none()
        if hit is not None:
            return await resolve(db, hit.id)
    alias = (
        await db.execute(
            select(InstrumentAlias.instrument_id)
            .where(
                InstrumentAlias.is_deleted.is_(False),
                InstrumentAlias.alias_normalised == normalise_name(key),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if alias is None:
        return None
    return await resolve(db, alias)


async def _add_alias(
    db: AsyncSession,
    instrument_id: uuid.UUID,
    text: str,
    alias_type: str,
    user_id: uuid.UUID | None,
) -> InstrumentAlias | None:
    """Add an alias unless that spelling already exists; a taken one is left as it is."""
    normalised = normalise_name(text)
    if not normalised:
        return None
    taken = (
        await db.execute(
            select(InstrumentAlias.id).where(
                InstrumentAlias.alias_normalised == normalised,
                InstrumentAlias.alias_type == alias_type,
                InstrumentAlias.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if taken is not None:
        return None
    alias = InstrumentAlias(
        id=uuid.uuid4(),
        instrument_id=instrument_id,
        alias_normalised=normalised,
        alias_type=alias_type,
        confirmed_by=user_id,
        is_deleted=False,
        created_by=user_id,
    )
    try:
        # A savepoint: a concurrent insert of the same spelling loses without ending the
        # caller's transaction.
        async with db.begin_nested():
            db.add(alias)
            await db.flush()
    except IntegrityError as exc:
        if _constraint(exc) == ALIAS_CONSTRAINT:
            return None
        raise
    return alias


def _clean(changes: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in changes.items():
        if isinstance(value, str):
            value = value.strip()
            if key in UPPER:
                value = value.upper()
            if value == "" and key not in REQUIRED:
                value = None
        out[key] = value
    return out


async def create_instrument(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, fields: dict[str, Any]
) -> Instrument:
    values = _clean(fields)
    if not values.get("name"):
        raise invalid("This field is required.", "name", "REQUIRED")
    await _lock_user(db, auth.user.id)
    status = values.get("status", "active")
    if status == "merged":
        raise invalid("Use the merge tool to merge an instrument.", "status")
    instrument = Instrument(
        id=uuid.uuid4(),
        **{k: v for k, v in values.items() if k in EDITABLE},
        source="manual",
        data_version=0,
        is_deleted=False,
        created_by=auth.user.id,
    )
    if status == "active":
        instrument.verified_by = auth.user.id
        instrument.verified_at = _now()
    db.add(instrument)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _constraint(exc) == ISIN_CONSTRAINT:
            raise _duplicate_isin(str(values.get("isin"))) from exc
        raise
    await db.refresh(instrument)
    await _add_alias(db, instrument.id, instrument.name, "name", auth.user.id)
    await write_audit(
        db,
        _event(
            ctx, auth, "CREATE", "instrument", instrument.id, after=instrument_summary(instrument)
        ),
    )
    await db.commit()
    return instrument


async def update_instrument(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    instrument_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    expected_version: int | None,
) -> Instrument:
    """`changes` holds only the fields sent. A name change keeps the old name as an alias, and
    moving an instrument to Active verifies it. A merged instrument is not edited."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise AppError(400, f"These fields cannot be changed: {', '.join(sorted(unknown))}.")
    values = _clean(changes)
    for name in REQUIRED & set(values):
        if values[name] is None or values[name] == "":
            raise invalid("This field is required.", name, "REQUIRED")
    if values.get("status") == "merged":
        raise invalid("Use the merge tool to merge an instrument.", "status")
    await _lock_user(db, auth.user.id)
    instrument = await get_instrument(db, instrument_id, lock=True)
    if instrument.status == "merged":
        raise AppError(409, "A merged instrument cannot be edited.", [{"code": "MERGED"}])
    if expected_version is not None and expected_version != instrument.data_version:
        raise AppError(
            409,
            "This instrument was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {instrument.data_version}"}],
        )
    before = instrument_summary(instrument)
    old_name = instrument.name
    changed = {k: v for k, v in values.items() if getattr(instrument, k) != v}
    if changed:
        for key, value in changed.items():
            setattr(instrument, key, value)
        # An Admin's edit counts as a review: the seed loaders no longer overwrite this row.
        instrument.verified_by = auth.user.id
        instrument.verified_at = _now()
        instrument.data_version += 1
        instrument.updated_at = _now()
        instrument.updated_by = auth.user.id
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            if _constraint(exc) == ISIN_CONSTRAINT:
                raise _duplicate_isin(str(values.get("isin"))) from exc
            raise
        if "name" in changed:
            await _add_alias(db, instrument.id, old_name, "old_name", auth.user.id)
            await _add_alias(db, instrument.id, instrument.name, "name", auth.user.id)
        await write_audit(
            db,
            _event(ctx, auth, "UPDATE", "instrument", instrument.id, before=before,
                   after=instrument_summary(instrument)),
        )  # fmt: skip
        if {"asset_class", "currency"} & set(changed):
            await queue_holders_of(db, [instrument.id])
    await db.commit()
    return instrument


async def add_alias(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    instrument_id: uuid.UUID,
    *,
    alias: str,
    alias_type: str,
) -> InstrumentAlias:
    normalised = normalise_name(alias)
    if not normalised:
        raise invalid("Enter the alias.", "alias", "REQUIRED")
    await _lock_user(db, auth.user.id)
    instrument = await get_instrument(db, instrument_id, lock=True)
    if instrument.status == "merged":
        raise AppError(409, "A merged instrument cannot be edited.", [{"code": "MERGED"}])
    row = await _add_alias(db, instrument_id, alias, alias_type, auth.user.id)
    if row is None:
        raise AppError(
            409,
            "That alias already belongs to an instrument.",
            [{"code": "DUPLICATE", "field": "alias"}],
        )
    await write_audit(
        db,
        _event(ctx, auth, "CREATE", "instrument_alias", row.id,
               after={"instrument_id": str(instrument_id), "alias": normalised,
                      "alias_type": alias_type}),
    )  # fmt: skip
    await db.commit()
    return row


async def delete_alias(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    instrument_id: uuid.UUID,
    alias_id: uuid.UUID,
) -> None:
    await _lock_user(db, auth.user.id)
    await get_instrument(db, instrument_id, lock=True)
    row = (
        await db.execute(
            select(InstrumentAlias)
            .where(
                InstrumentAlias.id == alias_id,
                InstrumentAlias.instrument_id == instrument_id,
                InstrumentAlias.is_deleted.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(404, "Alias not found.")
    row.is_deleted = True
    row.deleted_at = _now()
    row.deleted_by = auth.user.id
    row.deleted_reason = "removed"
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "DELETE", "instrument_alias", row.id,
               before={"instrument_id": str(instrument_id), "alias": row.alias_normalised,
                       "alias_type": row.alias_type}),
    )  # fmt: skip
    await db.commit()


async def _repoint_firm_views(
    db: AsyncSession, auth: AuthContext, source: Instrument, target: Instrument
) -> tuple[int, int]:
    """The firm views on the source move to the target (history included). A current firm view
    on the target stays, and the source's one is archived."""
    rows = list(
        (await db.execute(select(FirmView).where(FirmView.instrument_id == source.id))).scalars()
    )
    kept = await db.scalar(
        select(FirmView.id).where(
            FirmView.instrument_id == target.id,
            FirmView.is_deleted.is_(False),
            FirmView.superseded_by.is_(None),
        )
    )
    now = _now()
    dropped = 0
    for row in rows:
        if kept is not None and not row.is_deleted and row.superseded_by is None:
            row.is_deleted, row.deleted_at, row.deleted_by = True, now, auth.user.id
            row.deleted_reason = f"Merged into {target.name}; the view on that instrument is kept."
            dropped += 1
    await db.flush()  # the archived one leaves the one-current-view index first
    for row in rows:
        row.instrument_id = target.id
        row.updated_at, row.updated_by = now, auth.user.id
    await db.flush()
    return len(rows), dropped


async def _repoint_views(
    db: AsyncSession, auth: AuthContext, source: Instrument, target: Instrument
) -> tuple[int, int]:
    """Client views on the source move to the target (history included). A client that already
    has a current view on the target keeps it, and the source's current view is archived."""
    rows = list(
        (
            await db.execute(select(ClientView).where(ClientView.instrument_id == source.id))
        ).scalars()
    )
    if not rows:
        return 0, 0
    has_current = set(
        (
            await db.execute(
                select(ClientView.client_id).where(
                    ClientView.instrument_id == target.id,
                    ClientView.is_deleted.is_(False),
                    ClientView.superseded_by.is_(None),
                )
            )
        ).scalars()
    )
    now = _now()
    moved = dropped = 0
    clients: set[uuid.UUID] = set()
    for row in rows:
        live_current = not row.is_deleted and row.superseded_by is None
        if live_current and row.client_id in has_current:
            row.is_deleted, row.deleted_at, row.deleted_by = True, now, auth.user.id
            row.deleted_reason = f"Merged into {target.name}; the view on that instrument is kept."
            dropped += 1
            clients.add(row.client_id)
        elif live_current:
            clients.add(row.client_id)
    await db.flush()  # the archived ones leave the one-current-view index first
    for row in rows:
        row.instrument_id = target.id
        row.updated_at, row.updated_by = now, auth.user.id
        moved += 1
    await db.flush()
    if clients:
        await db.execute(
            sa_update(Client)
            .where(Client.id.in_(clients))
            .values(data_version=Client.data_version + 1)
        )
    return moved - dropped, dropped


async def merge_instruments(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    *,
    reason: str,
) -> Instrument:
    """Merge A (the source) into B (the target) in one transaction: A's aliases move to B, A's
    names become aliases of B, A's client and firm views move to B, and A becomes `merged`
    pointing at B. Where B already has a current view, that one stays and A's is archived. Holding
    lines resolve to the survivor when they are read; prices will follow. Returns B."""
    if source_id == target_id:
        raise AppError(400, "Choose a different instrument to merge into.", [{"code": "INVALID"}])
    await _lock_user(db, auth.user.id)
    locked: dict[uuid.UUID, Instrument] = {}
    for iid in sorted((source_id, target_id), key=str):  # a fixed order: no deadlock
        locked[iid] = await get_instrument(db, iid, lock=True)
    source, target = locked[source_id], locked[target_id]
    for row in (source, target):
        if row.status == "merged":
            raise AppError(
                409, f"{row.name} is already merged.", [{"code": "MERGED", "field": "targetId"}]
            )
    before = {"source": instrument_summary(source), "target": instrument_summary(target)}
    target_aliases = {(a.alias_normalised, a.alias_type) for a in await list_aliases(db, target.id)}
    moved = 0
    for alias in await list_aliases(db, source.id):
        if (alias.alias_normalised, alias.alias_type) in target_aliases:
            alias.is_deleted = True  # the target already has this spelling
            alias.deleted_at = _now()
            alias.deleted_by = auth.user.id
            alias.deleted_reason = "merged"
        else:
            alias.instrument_id = target.id
            moved += 1
    await db.flush()
    views_moved, views_dropped = await _repoint_views(db, auth, source, target)
    firm_moved, firm_dropped = await _repoint_firm_views(db, auth, source, target)
    await _add_alias(db, target.id, source.name, "old_name", auth.user.id)
    source.status = "merged"
    source.merged_into_id = target.id
    source.data_version += 1
    source.updated_at = _now()
    source.updated_by = auth.user.id
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "INSTRUMENT_MERGE", "instrument", source.id, before=before,
               after={"source": instrument_summary(source), "target": instrument_summary(target),
                      "aliases_moved": moved, "views_moved": views_moved,
                      "views_dropped": views_dropped, "firm_views_moved": firm_moved,
                      "firm_views_dropped": firm_dropped},
               reason=reason),
    )  # fmt: skip
    await queue_holders_of(db, [source.id, target.id])
    await db.commit()
    return target


def num(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def instrument_view(i: Instrument, merged_into: Instrument | None = None) -> dict[str, Any]:
    return {
        "id": str(i.id),
        "isin": i.isin,
        "name": i.name,
        "shortName": i.short_name,
        "assetClass": i.asset_class,
        "subClass": i.sub_class,
        "nseSymbol": i.nse_symbol,
        "bseCode": i.bse_code,
        "amfiCode": i.amfi_code,
        "ticker": i.ticker,
        "exchange": i.exchange,
        "country": i.country,
        "currency": i.currency,
        "sector": i.sector,
        "crestSector": i.crest_sector,
        "mfCategory": i.mf_category,
        "fundHouse": i.fund_house,
        "plan": i.plan,
        "option": i.option,
        "expenseRatio": num(i.expense_ratio),
        "status": i.status,
        "mergedIntoId": str(i.merged_into_id) if i.merged_into_id else None,
        "mergedIntoName": merged_into.name if merged_into else None,
        "verifiedAt": i.verified_at.isoformat() if i.verified_at else None,
        "source": i.source,
        "dataVersion": i.data_version,
        "createdAt": i.created_at.isoformat(),
        "updatedAt": i.updated_at.isoformat() if i.updated_at else None,
    }


def alias_view(a: InstrumentAlias) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "alias": a.alias_normalised,
        "aliasType": a.alias_type,
        "confirmed": a.confirmed_by is not None,
        "createdAt": a.created_at.isoformat(),
    }
