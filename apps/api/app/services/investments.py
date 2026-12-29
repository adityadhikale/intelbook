"""Client investments (PLAN.md M8, §17.2): one account's investment in one product, and the
fee terms that apply to it.

Read: every role. Create, update, add fee terms: Analyst and Admin. Every change is audited
in the same transaction and moves the investment's data_version on (If-Match, §17.1).

Lock order: the editor (user), the client, the account (key share), the product (key share),
then the investment FOR UPDATE. An account or product soft delete counts these rows after
taking its own lock, so it sees an investment saved at the same moment.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.product import ClientInvestment, Product
from app.services import fees, totals
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import _constraint, _lock_user
from app.services.holders import _live_client
from app.services.products import get_product

logger = logging.getLogger("intelbook.investments")

EDITABLE = ("start_date", "end_date", "committed_amount", "subscribed_amount", "currency", "status")
REQUIRED = frozenset({"start_date", "currency", "status"})
API_FIELD = {
    "start_date": "startDate", "end_date": "endDate", "committed_amount": "committedAmount",
    "subscribed_amount": "subscribedAmount", "product_id": "productId", "fee_party": "feeParty",
}  # fmt: skip
KEY_CONSTRAINT = "uq_ib_client_investments_account_product_start_live"


@dataclass(frozen=True)
class InvestmentRow:
    investment: ClientInvestment
    account: Account
    product: Product
    client: Client


def _now() -> datetime:
    return datetime.now(UTC)


def _err(message: str, name: str, code: str = "INVALID") -> AppError:
    return AppError(400, message, [{"code": code, "field": API_FIELD.get(name, name)}])


def check_amounts(committed: Decimal | None, subscribed: Decimal | None) -> None:
    for name, value in (("committed_amount", committed), ("subscribed_amount", subscribed)):
        if value is not None and value < 0:
            raise _err("An amount must not be negative.", name)


def check_dates(start: date, end: date | None) -> None:
    if end is not None and end < start:
        raise _err("The end date cannot be before the start date.", "end_date")


def investment_summary(inv: ClientInvestment) -> dict[str, Any]:
    return {
        "account_id": str(inv.account_id),
        "product_id": str(inv.product_id),
        "start_date": inv.start_date,
        "end_date": inv.end_date,
        "committed_amount": inv.committed_amount,
        "subscribed_amount": inv.subscribed_amount,
        "currency": inv.currency,
        "status": inv.status,
        "data_version": inv.data_version,
    }


def _event(
    ctx: RequestInfo,
    auth: AuthContext,
    event_type: str,
    inv: ClientInvestment,
    client_id: uuid.UUID,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        entity_type="client_investment",
        entity_id=inv.id,
        client_id=client_id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        before_state=before,
        after_state=after,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def _duplicate() -> AppError:
    return AppError(
        409,
        "This account already has an investment in this product starting on that date.",
        [{"code": "DUPLICATE", "field": "startDate"}],
    )


async def _live_account(db: AsyncSession, account_id: uuid.UUID, *, lock: bool = False) -> Account:
    query = select(Account).where(Account.id == account_id, Account.is_deleted.is_(False))
    if lock:
        # Key share: an account soft delete (FOR UPDATE) waits until this change commits.
        query = query.with_for_update(key_share=True)
    account = (
        await db.execute(query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if account is None:
        raise AppError(404, "Account not found.")
    return account


async def _account_client(db: AsyncSession, account_id: uuid.UUID) -> uuid.UUID:
    client_id = (
        await db.execute(select(Account.client_id).where(Account.id == account_id))
    ).scalar_one_or_none()
    if client_id is None:
        raise AppError(404, "Account not found.")
    return client_id


async def _investment_account(db: AsyncSession, investment_id: uuid.UUID) -> uuid.UUID:
    account_id = (
        await db.execute(
            select(ClientInvestment.account_id).where(ClientInvestment.id == investment_id)
        )
    ).scalar_one_or_none()
    if account_id is None:
        raise AppError(404, "Investment not found.")
    return account_id


async def _rows(db: AsyncSession, *conditions: Any) -> list[InvestmentRow]:
    rows = await db.execute(
        select(ClientInvestment, Account, Product, Client)
        .join(Account, Account.id == ClientInvestment.account_id)
        .join(Product, Product.id == ClientInvestment.product_id)
        .join(Client, Client.id == Account.client_id)
        .where(
            ClientInvestment.is_deleted.is_(False),
            Account.is_deleted.is_(False),
            Client.is_deleted.is_(False),
            *conditions,
        )
        .order_by(ClientInvestment.start_date.desc(), Product.name)
        .execution_options(populate_existing=True)
    )
    return [InvestmentRow(*row) for row in rows.all()]


async def list_investments(db: AsyncSession, account_id: uuid.UUID) -> list[InvestmentRow]:
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, missing="Account not found.")
    await _live_account(db, account_id)
    return await _rows(db, ClientInvestment.account_id == account_id)


async def get_investment(db: AsyncSession, investment_id: uuid.UUID) -> InvestmentRow:
    rows = await _rows(db, ClientInvestment.id == investment_id)
    if not rows:
        raise AppError(404, "Investment not found.")
    return rows[0]


async def create_investment(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    account_id: uuid.UUID,
    *,
    product_id: uuid.UUID,
    start_date: date,
    end_date: date | None,
    committed_amount: Decimal | None,
    subscribed_amount: Decimal | None,
    currency: str,
    status: str,
    commit: bool = True,
) -> InvestmentRow:
    check_amounts(committed_amount, subscribed_amount)
    check_dates(start_date, end_date)
    await _lock_user(db, auth.user.id)
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, lock=True, missing="Account not found.")
    await _live_account(db, account_id, lock=True)
    try:
        product = await get_product(db, product_id, lock=True)
    except AppError as exc:
        raise _err("Product not found.", "product_id", "NOT_FOUND") from exc
    if product.status == "closed":
        raise _err("This product is closed.", "product_id")
    inv = ClientInvestment(
        id=uuid.uuid4(),
        account_id=account_id,
        product_id=product_id,
        start_date=start_date,
        end_date=end_date,
        committed_amount=committed_amount,
        subscribed_amount=subscribed_amount,
        currency=currency,
        status=status,
        data_version=0,
        is_deleted=False,
        created_by=auth.user.id,
    )
    db.add(inv)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _constraint(exc) == KEY_CONSTRAINT:
            raise _duplicate() from exc
        raise
    await db.refresh(inv)
    await write_audit(
        db, _event(ctx, auth, "CREATE", inv, client_id, after=investment_summary(inv))
    )
    await totals.queue(db)
    if commit:
        await db.commit()
    return await get_investment(db, inv.id)


async def update_investment(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    investment_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    expected_version: int | None,
    commit: bool = True,
) -> InvestmentRow:
    """`changes` holds only the fields sent; an optional field sent as null is cleared. The
    account and the product do not change: a new investment is a new row."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise AppError(400, f"These fields cannot be changed: {', '.join(sorted(unknown))}.")
    for name in REQUIRED & set(changes):
        if changes[name] is None:
            raise _err("This field is required.", name, "REQUIRED")
    await _lock_user(db, auth.user.id)
    account_id = await _investment_account(db, investment_id)
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, lock=True, missing="Investment not found.")
    await _live_account(db, account_id, lock=True)
    inv = (
        await db.execute(
            select(ClientInvestment)
            .where(ClientInvestment.id == investment_id, ClientInvestment.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if inv is None:
        raise AppError(404, "Investment not found.")
    if expected_version is not None and expected_version != inv.data_version:
        raise AppError(
            409,
            "This investment was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {inv.data_version}"}],
        )
    before = investment_summary(inv)
    changed = {k: v for k, v in changes.items() if getattr(inv, k) != v}
    if changed:
        merged = {k: changed.get(k, getattr(inv, k)) for k in ("start_date", "end_date")}
        check_dates(merged["start_date"], merged["end_date"])
        check_amounts(
            changed.get("committed_amount", inv.committed_amount),
            changed.get("subscribed_amount", inv.subscribed_amount),
        )
        for key, value in changed.items():
            setattr(inv, key, value)
        inv.data_version += 1
        inv.updated_at = _now()
        inv.updated_by = auth.user.id
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            if _constraint(exc) == KEY_CONSTRAINT:
                raise _duplicate() from exc
            raise
        await write_audit(
            db,
            _event(ctx, auth, "UPDATE", inv, client_id, before=before,
                   after=investment_summary(inv)),
        )  # fmt: skip
        await totals.queue(db)
    if commit:
        await db.commit()
    return await get_investment(db, investment_id)


async def delete_investment(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    investment_id: uuid.UUID,
    *,
    reason: str,
    expected_version: int | None,
) -> None:
    """Soft delete with a reason. Its own fee terms stay in the history."""
    await _lock_user(db, auth.user.id)
    account_id = await _investment_account(db, investment_id)
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, lock=True, missing="Investment not found.")
    await _live_account(db, account_id, lock=True)
    inv = (
        await db.execute(
            select(ClientInvestment)
            .where(ClientInvestment.id == investment_id, ClientInvestment.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if inv is None:
        raise AppError(404, "Investment not found.")
    if expected_version is not None and expected_version != inv.data_version:
        raise AppError(
            409,
            "This investment was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {inv.data_version}"}],
        )
    before = investment_summary(inv)
    inv.is_deleted = True
    inv.deleted_at = _now()
    inv.deleted_by = auth.user.id
    inv.deleted_reason = reason
    inv.data_version += 1
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "DELETE", inv, client_id, before=before, after=investment_summary(inv)),
    )
    await totals.queue(db)
    await db.commit()


async def add_investment_fees(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    account_id: uuid.UUID,
    *,
    investment_id: uuid.UUID,
    approved: bool,
    commit: bool = True,
    **terms: Any,
) -> Any:
    """New effective-dated fee terms for one of this account's investments."""
    await _lock_user(db, auth.user.id)
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, lock=True, missing="Account not found.")
    await _live_account(db, account_id, lock=True)
    inv = (
        await db.execute(
            select(ClientInvestment)
            .where(
                ClientInvestment.id == investment_id,
                ClientInvestment.account_id == account_id,
                ClientInvestment.is_deleted.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if inv is None:
        raise _err("Investment not found on this account.", "investment_id", "NOT_FOUND")
    await totals.queue(db)
    return await fees.add_fee_schedule(
        db, ctx, auth, scope="client_investment", scope_id=inv.id, client_id=client_id,
        approved=approved, commit=commit, **terms,
    )  # fmt: skip


async def list_client_fees(db: AsyncSession, client_id: uuid.UUID) -> list[Any]:
    """CREST's own advisory fee terms for the client as a whole (M8, scope crest_client)."""
    await _live_client(db, client_id, lock=False, missing="Client not found.")
    return await fees.list_fees(db, "crest_client", [client_id])


async def add_client_fees(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    client_id: uuid.UUID,
    *,
    approved: bool,
    **terms: Any,
) -> Any:
    """New CREST fee terms for a client. They apply to every account that has no CREST fee of
    its own on an investment."""
    if terms["fee_party"] != "crest":
        raise _err("Only CREST's own fee is set for a client.", "fee_party")
    await _lock_user(db, auth.user.id)
    await _live_client(db, client_id, lock=True, missing="Client not found.")
    await totals.queue(db)
    return await fees.add_fee_schedule(
        db, ctx, auth, scope="crest_client", scope_id=client_id, client_id=client_id,
        approved=approved, **terms,
    )  # fmt: skip


async def list_account_fees(db: AsyncSession, account_id: uuid.UUID) -> list[Any]:
    rows = await list_investments(db, account_id)
    return await fees.list_fees(db, "client_investment", [r.investment.id for r in rows])


def investment_view(row: InvestmentRow) -> dict[str, Any]:
    i = row.investment

    def num(value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    return {
        "id": str(i.id),
        "accountId": str(i.account_id),
        "accountCode": row.account.account_code,
        "clientId": str(row.client.id),
        "productId": str(i.product_id),
        "productName": row.product.name,
        "startDate": i.start_date.isoformat(),
        "endDate": i.end_date.isoformat() if i.end_date else None,
        "committedAmount": num(i.committed_amount),
        "subscribedAmount": num(i.subscribed_amount),
        "currency": i.currency,
        "status": i.status,
        "dataVersion": i.data_version,
        "createdAt": i.created_at.isoformat(),
        "updatedAt": i.updated_at.isoformat() if i.updated_at else None,
    }
