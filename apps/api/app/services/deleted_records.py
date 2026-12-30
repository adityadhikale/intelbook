"""Admin → Restore (PLAN.md M11, §17.2, §22.5): the soft-deleted records, and bringing one back.

A record comes back exactly as it was when it was deleted. What it sits under must be live
first (client, then holder, then account; the product too), and it never displaces a live
record: where one has taken its place (same PAN, product name, plan or view) the restore is
refused. Restoring a client brings back everything that was live under it, because deleting
the client did not touch those rows.

Holdings are not here: they are kept as snapshot versions, restored on the account page.

Lock order, as everywhere: the editor (user), the client (FOR UPDATE, so nothing else changes
this client meanwhile), then the record, then a product it needs. A record on an instrument
locks the instrument before the client, as a merge does, so the two run one after the other.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import ColumnElement, String, cast, func, literal, null, select, union_all
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.advisory import (
    ActionItem,
    AllocationPlan,
    AllocationPlanLine,
    ClientView,
    DataRequest,
    FirmView,
    ReconciliationNote,
    ReviewNote,
)
from app.models.client import Client, ClientBusinessLine
from app.models.holder import Holder
from app.models.instrument import Instrument, InstrumentAlias
from app.models.product import ClientInvestment, Product
from app.models.user import User
from app.services.allocation_plans import _active, _versions
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo, require_recent_mfa
from app.services.clients import _constraint, _lock_user
from app.services.daily_values import queue_client
from app.services.holders import PAN_CONSTRAINT
from app.services.products import same_name

EntityType = Literal[
    "client", "client_business_line", "holder", "account", "client_investment", "product",
    "instrument_alias", "review_note", "action_item", "data_request", "reconciliation_note",
    "allocation_plan", "client_view", "firm_view",
]  # fmt: skip


def _refuse(message: str, code: str) -> AppError:
    return AppError(409, message, [{"code": code}])


def _parent(what: str) -> AppError:
    return _refuse(f"{what} is deleted. Restore it first.", "PARENT_DELETED")


async def _get(db: AsyncSession, model: Any, item_id: uuid.UUID, *, share: bool = False) -> Any:
    """The row, deleted or not: locked for the change, or key-shared when only relied on."""
    return (
        await db.execute(
            select(model)
            .where(model.id == item_id)
            .with_for_update(key_share=share)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


# --- What must hold before a record comes back -------------------------------------------


async def _need_product(db: AsyncSession, product_id: uuid.UUID | None) -> None:
    if product_id is None:
        return
    product = await _get(db, Product, product_id, share=True)
    if product.is_deleted:
        raise _parent(f"The product {product.name}")


async def _check_product(db: AsyncSession, row: Product) -> None:
    if await same_name(db, row.name, but=row.id) is not None:
        raise _taken("product")


async def _check_account(db: AsyncSession, row: Account) -> None:
    holder = await _get(db, Holder, row.holder_id, share=True)
    if holder.is_deleted:
        raise _parent(f"The holder {holder.name} ({holder.holder_code})")
    await _need_product(db, row.product_id)


async def _check_investment(db: AsyncSession, row: ClientInvestment) -> None:
    account = await _get(db, Account, row.account_id, share=True)
    if account.is_deleted:
        raise _parent(f"The account {account.account_code}")
    await _need_product(db, row.product_id)


async def _check_alias(db: AsyncSession, row: InstrumentAlias) -> None:
    instrument = await db.get_one(Instrument, row.instrument_id, populate_existing=True)
    if instrument.status == "merged":
        raise _refuse(
            f"{instrument.name} was merged into another instrument. Add the alias to that one.",
            "MERGED",
        )


async def _check_plan(db: AsyncSession, row: AllocationPlan) -> None:
    if row.status == "superseded":
        return
    name = " ".join(row.plan_name.split())
    for other in await _versions(db, row.client_id, name, row.plan_date):
        # The name is compared as the portal does, so in any case or spacing.
        if other.id != row.id and not other.is_deleted and other.status != "superseded":
            raise _taken("allocation_plan")
    if row.status == "active" and await _active(db, row.client_id, name):
        raise _taken("allocation_plan")  # one active plan per name, on any date (M7)


async def _check_action(db: AsyncSession, row: ActionItem) -> None:
    """No live action points at a deleted note: the link is dropped if its note is gone."""
    if row.review_note_id is not None:
        note = await _get(db, ReviewNote, row.review_note_id, share=True)
        if note.is_deleted:
            row.review_note_id = None


# --- The kinds of record -------------------------------------------------------------------


@dataclass(frozen=True)
class Kind:
    name: str  # as in "Holder restored."
    model: Any
    label: ColumnElement[Any]  # what the list shows
    joins: tuple[tuple[Any, ColumnElement[bool]], ...] = ()
    # The client it belongs to; None for firm-wide records.
    client_id: Any = None
    check: Callable[[AsyncSession, Any], Awaitable[None]] | None = None
    taken: str = "A live record has taken its place."
    internal: bool = False  # its text never goes into the audit log


def _words(column: Any) -> ColumnElement[Any]:
    return func.replace(column, "_", " ")


KINDS: dict[str, Kind] = {
    "client": Kind("Client", Client, Client.name + literal(""), client_id=Client.id),
    "client_business_line": Kind(
        "Business line", ClientBusinessLine,
        func.upper(_words(ClientBusinessLine.business_line)),
        client_id=ClientBusinessLine.client_id,
        taken="The client already has this business line.",
    ),
    "holder": Kind(
        "Holder", Holder, Holder.name + " (" + Holder.holder_code + ")",
        client_id=Holder.client_id,
        taken="Another live holder of this client has the same PAN.",
    ),
    "account": Kind(
        "Account", Account, Account.account_code + " (" + Account.provider + ")",
        client_id=Account.client_id, check=_check_account,
    ),
    "client_investment": Kind(
        "Client investment", ClientInvestment,
        Product.name + " in " + Account.account_code + " from "
        + func.to_char(ClientInvestment.start_date, "DD-Mon-YYYY"),
        joins=((Account, Account.id == ClientInvestment.account_id),
               (Product, Product.id == ClientInvestment.product_id)),
        client_id=Account.client_id, check=_check_investment,
        taken="The account already has an investment in this product starting on that date.",
    ),
    "product": Kind(
        "Product", Product, Product.name + literal(""), check=_check_product,
        taken="A live product has the same name. Rename it first.",
    ),
    "instrument_alias": Kind(
        "Alias", InstrumentAlias, InstrumentAlias.alias_normalised + " for " + Instrument.name,
        # An alias dropped by a merge is not offered: its instrument is gone for good.
        joins=((Instrument, (Instrument.id == InstrumentAlias.instrument_id)
                & (Instrument.status != "merged")),),
        check=_check_alias, taken="That alias now belongs to an instrument.",
    ),
    "review_note": Kind(
        "Review note", ReviewNote, ReviewNote.theme + literal(""), client_id=ReviewNote.client_id
    ),
    "action_item": Kind(
        "Action item", ActionItem, ActionItem.title + literal(""),
        client_id=ActionItem.client_id, check=_check_action,
    ),
    "data_request": Kind(
        "Data request", DataRequest, DataRequest.item + literal(""),
        client_id=DataRequest.client_id,
    ),
    "reconciliation_note": Kind(
        "Reconciliation note", ReconciliationNote, ReconciliationNote.topic + literal(""),
        client_id=ReconciliationNote.client_id, internal=True,
    ),
    "allocation_plan": Kind(
        "Allocation plan", AllocationPlan,
        AllocationPlan.plan_name + ", "
        + func.to_char(AllocationPlan.plan_date, "DD-Mon-YYYY")
        + " (version " + cast(AllocationPlan.version_num, String) + ")",
        client_id=AllocationPlan.client_id, check=_check_plan,
        taken="A live plan has the same name. Archive it first.",
    ),
    "client_view": Kind(
        "Client view", ClientView, Instrument.name + ": " + _words(ClientView.view),
        joins=((Instrument, Instrument.id == ClientView.instrument_id),),
        client_id=ClientView.client_id,
        taken="The client already has a current view on this instrument. Remove it first.",
    ),
    "firm_view": Kind(
        "Firm view", FirmView, Instrument.name + ": " + _words(FirmView.view),
        joins=((Instrument, Instrument.id == FirmView.instrument_id),),
        taken="There is already a current firm view on this instrument. Remove it first.",
    ),
}  # fmt: skip

# The unique indexes a returning record can run into.
CONFLICTS = frozenset(
    {
        "ix_ib_client_business_lines_client_id_business_line", PAN_CONSTRAINT,
        "uq_ib_client_investments_account_product_start_live", "uq_ib_products_name_live",
        "uq_ib_instrument_aliases_alias_live", "uq_ib_allocation_plans_live",
        "uq_ib_client_views_current", "uq_ib_firm_views_current",
    }
)  # fmt: skip


def _taken(entity_type: str) -> AppError:
    return _refuse(KINDS[entity_type].taken, "TAKEN")


# --- The list ------------------------------------------------------------------------------


def _deleted(entity_type: str) -> Any:
    kind = KINDS[entity_type]
    model = kind.model
    client_id = null() if kind.client_id is None else kind.client_id
    query = select(
        literal(entity_type).label("entity_type"),
        model.id.label("id"),
        kind.label.label("label"),
        cast(client_id, UUID(as_uuid=True)).label("client_id"),
        model.deleted_at.label("deleted_at"),
        model.deleted_by.label("deleted_by"),
        model.deleted_reason.label("deleted_reason"),
    ).select_from(model)
    for table, on in kind.joins:
        query = query.join(table, on)
    return query.where(model.is_deleted.is_(True))


async def list_deleted(
    db: AsyncSession, entity_type: str | None, *, page: int, page_size: int
) -> tuple[list[dict[str, Any]], int]:
    """Newest deletion first, of one kind or all."""
    kinds = [entity_type] if entity_type else list(KINDS)
    parts = [_deleted(k) for k in kinds]
    union: Any = union_all  # untyped: mypy 2.4.1 crashes on a call with a list of Any
    gone = (union(*parts) if len(parts) > 1 else parts[0]).subquery()
    total = (await db.execute(select(func.count()).select_from(gone))).scalar_one()
    columns: list[Any] = [
        *gone.c, User.full_name, Client.client_code, Client.name.label("client_name"),
        Client.is_deleted.label("client_deleted"),
    ]  # fmt: skip
    query: Any = select(*columns).select_from(gone)
    rows = await db.execute(
        query.outerjoin(User, User.id == gone.c.deleted_by)
        .outerjoin(Client, Client.id == gone.c.client_id)
        .order_by(gone.c.deleted_at.desc().nulls_last(), gone.c.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    return [
        {
            "entityType": r.entity_type,
            "id": str(r.id),
            "label": r.label,
            "clientId": str(r.client_id) if r.client_id else None,
            "clientCode": r.client_code,
            "clientName": r.client_name,
            "clientDeleted": bool(r.client_deleted),
            "deletedAt": r.deleted_at.isoformat() if r.deleted_at else None,
            "deletedByName": r.full_name,
            "deletedReason": r.deleted_reason,
        }
        for r in rows
    ], total


# --- Restore -------------------------------------------------------------------------------


async def _place(db: AsyncSession, kind: Kind, item_id: uuid.UUID) -> tuple[uuid.UUID | None, str]:
    """The client a record belongs to, and its label. Neither changes while it is deleted."""
    client_id = null() if kind.client_id is None else kind.client_id
    query = select(cast(client_id, UUID(as_uuid=True)), kind.label).select_from(kind.model)
    for table, on in kind.joins:
        query = query.outerjoin(table, on)
    row = (await db.execute(query.where(kind.model.id == item_id))).first()
    if row is None:
        raise AppError(404, "Not found.")
    return row[0], str(row[1] or "")


async def _lock_instrument(db: AsyncSession, kind: Kind, item_id: uuid.UUID) -> uuid.UUID | None:
    """FOR SHARE on the instrument of a view or alias: a merge of it waits, or is finished."""
    if not hasattr(kind.model, "instrument_id"):
        return None
    instrument_id: uuid.UUID | None = await db.scalar(
        select(kind.model.instrument_id).where(kind.model.id == item_id)
    )
    if instrument_id is not None:
        await db.execute(
            select(Instrument.id).where(Instrument.id == instrument_id).with_for_update(read=True)
        )
    return instrument_id


def _revive(row: Any, auth: AuthContext, now: datetime) -> None:
    row.is_deleted = False
    row.deleted_at = row.deleted_by = row.deleted_reason = None
    row.updated_at, row.updated_by = now, auth.user.id


async def restore(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, entity_type: EntityType,
    item_id: uuid.UUID, reason: str,
) -> str:  # fmt: skip
    """Bring one record back (Admin, recent MFA). Returns what it was, e.g. "Holder"."""
    require_recent_mfa(auth)  # §22.2
    kind = KINDS[entity_type]
    await _lock_user(db, auth.user.id)
    instrument_id = await _lock_instrument(db, kind, item_id)
    client_id, label = await _place(db, kind, item_id)
    client: Client | None = None
    if client_id is not None:
        client = await _get(db, Client, client_id)
        if client is not None and client.is_deleted and entity_type != "client":
            raise _parent(f"The client {client.name} ({client.client_code})")
    row: Any = client if entity_type == "client" else await _get(db, kind.model, item_id)
    if row is None:
        raise AppError(404, "Not found.")
    if not row.is_deleted:
        raise _refuse(f"This {kind.name.lower()} is not deleted any more.", "NOT_DELETED")
    if instrument_id is not None and row.instrument_id != instrument_id:
        raise _refuse("Its instrument was merged just now. Try again.", "CHANGED")
    now = datetime.now(UTC)
    before = {
        "deleted_at": row.deleted_at,
        "deleted_by": row.deleted_by,
        "deleted_reason": None if kind.internal else row.deleted_reason,
    }
    link = getattr(row, "review_note_id", None)
    try:
        # Inside the try: a check may flush a change of its own.
        if kind.check is not None:
            await kind.check(db, row)
        if entity_type == "allocation_plan":
            # The lines deleted with the plan, not ones removed from it earlier.
            lines = await db.execute(
                select(AllocationPlanLine).where(
                    AllocationPlanLine.plan_id == row.id,
                    AllocationPlanLine.is_deleted.is_(True),
                    AllocationPlanLine.deleted_at == row.deleted_at,
                )
            )
            for line in lines.scalars():
                _revive(line, auth, now)
        _revive(row, auth, now)
        if entity_type != "client" and hasattr(row, "data_version"):
            row.data_version += 1
        if client is not None:
            # An upload read before this restore is stale: it did not know the record.
            client.data_version += 1
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _constraint(exc) in CONFLICTS:
            raise _taken(entity_type) from exc
        raise
    after: dict[str, Any] = {} if kind.internal else {"record": label[:200]}
    if link is not None and row.review_note_id is None:
        before["review_note_id"], after["review_note_id"] = link, None
    await write_audit(
        db,
        AuditEvent(
            event_type="RESTORE", entity_type=entity_type, entity_id=row.id, client_id=client_id,
            user_id=auth.user.id, session_id=auth.session.id, before_state=before,
            after_state=after, reason=reason, ip_address=ctx.ip_address,
            user_agent=ctx.user_agent, request_id=ctx.request_id,
        ),
    )  # fmt: skip
    if entity_type in ("client", "account", "holder") and client_id is not None:
        await queue_client(db, client_id)
    await db.commit()
    return kind.name
