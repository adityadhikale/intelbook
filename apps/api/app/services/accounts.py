"""Accounts: where a holder's assets sit (PLAN.md M2, §9.3 Accounts sheet, §17.2).

Every read leaves out soft-deleted accounts and accounts of deleted clients. Every change is
audited in the same transaction and moves the account's data_version on (If-Match, §17.1).

The External Ref (DP ID and client ID, folio, PMS client code, broker account number) is
stored in full and shown in full to Analyst and Admin; a Viewer sees only its last four
characters (§9.3). The audit log holds it masked too, as it cannot be edited afterwards.

Lock order, the same as holders: the editor (user), then the client, then the holder, then
the account. ib_delete_user, a client soft delete and a holder soft delete take them in that
order too, so none can deadlock with a save here.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import ACCOUNT_CODE_PATTERN, Account
from app.models.client import Client
from app.models.holder import Holder
from app.models.holdings import Snapshot
from app.models.product import ClientInvestment, Product
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import IST, _constraint, _lock_user
from app.services.daily_values import queue_client
from app.services.holders import _live_client
from app.services.products import get_product

logger = logging.getLogger("intelbook.accounts")

EDITABLE = (
    "holder_id", "product_id", "label", "account_type", "provider", "external_ref",
    "depository", "dp_id", "currency", "is_advised", "sleeve", "status", "opened_on",
    "closed_on", "notes",
)  # fmt: skip
# What the daily values of an account depend on, besides its holdings.
VALUED_BY = frozenset({"is_advised", "status", "closed_on"})
REQUIRED = frozenset({"holder_id", "account_type", "provider", "currency", "is_advised", "status"})
API_FIELD = {
    "account_code": "accountCode", "holder_id": "holderId", "product_id": "productId",
    "account_type": "accountType",
    "external_ref": "externalRef", "dp_id": "dpId", "is_advised": "isAdvised",
    "opened_on": "openedOn", "closed_on": "closedOn",
}  # fmt: skip
CODE_CONSTRAINT = "uq_ib_accounts_client_id_account_code"


@dataclass(frozen=True)
class AccountRow:
    account: Account
    client: Client
    holder: Holder
    product: Product | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _invalid(message: str, name: str, code: str = "INVALID") -> AppError:
    return AppError(400, message, [{"code": code, "field": API_FIELD.get(name, name)}])


def normalise_code(code: str) -> str:
    value = code.strip().upper()
    if not re.match(ACCOUNT_CODE_PATTERN, value):
        raise _invalid(
            "Account Code must be 2 to 20 letters, digits or hyphens, e.g. SHAH-DMT-ZER.",
            "account_code",
        )
    return value


def normalise_currency(value: str) -> str:
    currency = value.strip().upper()
    if not re.match(r"^[A-Z]{3}$", currency):
        raise _invalid("Currency must be a 3-letter code such as INR or USD.", "currency")
    return currency


def mask_ref(value: str | None) -> str | None:
    """External Ref as a Viewer sees it: XXXX and the last four characters. A value of 8
    characters or fewer shows none of itself: four would be half or more of it."""
    if not value:
        return None
    return "XXXX" + value[-4:] if len(value) > 8 else "XXXX"


def check_dates(status: str, opened_on: date | None, closed_on: date | None) -> None:
    today = datetime.now(IST).date()
    if opened_on is not None and opened_on > today:
        raise _invalid("The opening date cannot be in the future.", "opened_on")
    if closed_on is not None and closed_on > today:
        raise _invalid("The closing date cannot be in the future.", "closed_on")
    if status == "closed" and closed_on is None:
        raise _invalid("A closed account needs a closing date.", "closed_on", "REQUIRED")
    if status == "active" and closed_on is not None:
        raise _invalid("An active account has no closing date.", "closed_on")
    if opened_on is not None and closed_on is not None and closed_on < opened_on:
        raise _invalid("The closing date cannot be before the opening date.", "closed_on")


def account_summary(account: Account) -> dict[str, Any]:
    """The audited view of an account: the External Ref and DP ID only masked."""
    return {
        "account_code": account.account_code,
        "holder_id": str(account.holder_id),
        "product_id": str(account.product_id) if account.product_id else None,
        "label": account.label,
        "account_type": account.account_type,
        "provider": account.provider,
        "external_ref_masked": mask_ref(account.external_ref),
        "depository": account.depository,
        "dp_id_masked": mask_ref(account.dp_id),
        "currency": account.currency,
        "is_advised": account.is_advised,
        "sleeve": account.sleeve,
        "status": account.status,
        "opened_on": account.opened_on,
        "closed_on": account.closed_on,
        "notes": account.notes,
        "data_version": account.data_version,
    }


def _event(
    ctx: RequestInfo,
    auth: AuthContext,
    event_type: str,
    account: Account,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        entity_type="account",
        entity_id=account.id,
        client_id=account.client_id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        before_state=before,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def _duplicate_code(code: str) -> AppError:
    return AppError(
        409,
        f"Account Code {code} is already in use in this client (or by a deleted account).",
        [{"code": "DUPLICATE", "field": "accountCode"}],
    )


def _save_error(exc: IntegrityError, code: str) -> AppError | None:
    return _duplicate_code(code) if _constraint(exc) == CODE_CONSTRAINT else None


async def _code_taken(db: AsyncSession, client_id: uuid.UUID, code: str) -> bool:
    found = await db.execute(
        select(Account.id).where(Account.client_id == client_id, Account.account_code == code)
    )
    return found.first() is not None


async def _live_holder(
    db: AsyncSession, holder_id: uuid.UUID, client_id: uuid.UUID, *, lock: bool = False
) -> Holder:
    """The holder an account sits under: live and in the same client (else 400, E-207)."""
    query = select(Holder).where(
        Holder.id == holder_id, Holder.client_id == client_id, Holder.is_deleted.is_(False)
    )
    if lock:
        # Key share: a holder soft delete (FOR UPDATE) waits until this change commits.
        query = query.with_for_update(key_share=True)
    holder = (
        await db.execute(query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if holder is None:
        raise _invalid("Holder not found in this client.", "holder_id", "NOT_FOUND")
    return holder


async def list_accounts(db: AsyncSession, client_id: uuid.UUID) -> list[AccountRow]:
    client = await _live_client(db, client_id)
    rows = await db.execute(
        select(Account, Holder, Product)
        .join(Holder, Holder.id == Account.holder_id)
        .outerjoin(Product, Product.id == Account.product_id)
        .where(Account.client_id == client_id, Account.is_deleted.is_(False))
        .order_by(Account.account_code)
        .execution_options(populate_existing=True)
    )
    return [AccountRow(a, client, h, p) for a, h, p in rows.all()]


async def get_account(db: AsyncSession, account_id: uuid.UUID) -> AccountRow:
    row = (
        await db.execute(
            select(Account, Client, Holder, Product)
            .join(Client, Client.id == Account.client_id)
            .join(Holder, Holder.id == Account.holder_id)
            .outerjoin(Product, Product.id == Account.product_id)
            .where(
                Account.id == account_id,
                Account.is_deleted.is_(False),
                Client.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise AppError(404, "Account not found.")
    return AccountRow(row[0], row[1], row[2], row[3])


async def _live_product(db: AsyncSession, product_id: uuid.UUID) -> Product:
    """The product an account links to, key-shared so it cannot be deleted under the save."""
    try:
        return await get_product(db, product_id, lock=True)
    except AppError as exc:
        raise _invalid("Product not found.", "product_id", "NOT_FOUND") from exc


def check_product(account_type: str, product_id: uuid.UUID | None) -> None:
    if account_type == "pms" and product_id is None:
        raise _invalid("A PMS account needs its product.", "product_id", "REQUIRED")


async def create_account(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    client_id: uuid.UUID,
    *,
    account_code: str,
    holder_id: uuid.UUID,
    product_id: uuid.UUID | None,
    label: str | None,
    account_type: str,
    provider: str,
    external_ref: str | None,
    depository: str | None,
    dp_id: str | None,
    currency: str,
    is_advised: bool,
    sleeve: str | None,
    status: str,
    opened_on: date | None,
    closed_on: date | None,
    notes: str | None,
    commit: bool = True,
) -> AccountRow:
    code = normalise_code(account_code)
    if not provider:
        raise _invalid("This field is required.", "provider", "REQUIRED")
    currency = normalise_currency(currency)
    check_dates(status, opened_on, closed_on)
    check_product(account_type, product_id)
    await _lock_user(db, auth.user.id)
    await _live_client(db, client_id, lock=True)
    await _live_holder(db, holder_id, client_id, lock=True)
    if product_id is not None:
        await _live_product(db, product_id)
    if await _code_taken(db, client_id, code):
        raise _duplicate_code(code)
    account = Account(
        id=uuid.uuid4(),
        client_id=client_id,
        holder_id=holder_id,
        product_id=product_id,
        account_code=code,
        label=label,
        account_type=account_type,
        provider=provider,
        external_ref=external_ref,
        depository=depository,
        dp_id=dp_id,
        currency=currency,
        is_advised=is_advised,
        sleeve=sleeve,
        status=status,
        opened_on=opened_on,
        closed_on=closed_on,
        notes=notes,
        data_version=0,
        is_deleted=False,
        created_by=auth.user.id,
    )
    db.add(account)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        error = _save_error(exc, code)
        if error is not None:
            raise error from exc
        raise
    await db.refresh(account)
    await write_audit(db, _event(ctx, auth, "CREATE", account, after=account_summary(account)))
    if commit:
        await db.commit()
    return await get_account(db, account.id)


async def _load_for_change(db: AsyncSession, account_id: uuid.UUID) -> Account:
    account = (
        await db.execute(
            select(Account)
            .where(Account.id == account_id, Account.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if account is None:
        raise AppError(404, "Account not found.")
    return account


def _check_version(account: Account, expected: int | None) -> None:
    if expected is not None and expected != account.data_version:
        raise AppError(
            409,
            "This account was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {account.data_version}"}],
        )


async def _account_client(db: AsyncSession, account_id: uuid.UUID) -> uuid.UUID:
    client_id = (
        await db.execute(select(Account.client_id).where(Account.id == account_id))
    ).scalar_one_or_none()
    if client_id is None:
        raise AppError(404, "Account not found.")
    return client_id


async def update_account(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    account_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    expected_version: int | None,
    commit: bool = True,
) -> AccountRow:
    """`changes` holds only the fields sent; a nullable field sent as null is cleared."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise AppError(400, f"These fields cannot be changed: {', '.join(sorted(unknown))}.")
    for name in REQUIRED & set(changes):
        if changes[name] is None:
            raise _invalid("This field is required.", name, "REQUIRED")
    if "currency" in changes:
        changes["currency"] = normalise_currency(changes["currency"])

    await _lock_user(db, auth.user.id)
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, lock=True, missing="Account not found.")
    if "holder_id" in changes:
        await _live_holder(db, changes["holder_id"], client_id, lock=True)
    account = await _load_for_change(db, account_id)
    if changes.get("product_id") is not None:
        await _live_product(db, changes["product_id"])  # after the account: lock order
    _check_version(account, expected_version)
    before = account_summary(account)

    code = account.account_code  # read before a rollback expires the row
    old_refs = {k: getattr(account, k) for k in ("external_ref", "dp_id")}
    changed = {k: v for k, v in changes.items() if getattr(account, k) != v}
    if changed:
        merged = {
            k: changed.get(k, getattr(account, k)) for k in ("status", "opened_on", "closed_on")
        }
        # Closing an account in the same save fills nothing in: the date must come with it.
        check_dates(merged["status"], merged["opened_on"], merged["closed_on"])
        check_product(
            changed.get("account_type", account.account_type),
            changed.get("product_id", account.product_id),
        )
        for key, value in changed.items():
            setattr(account, key, value)
        account.data_version += 1
        account.updated_at = _now()
        account.updated_by = auth.user.id
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            error = _save_error(exc, code)
            if error is not None:
                raise error from exc
            raise
        after = account_summary(account)
        # The audit holds the references masked; say when one changed even if its tail did not.
        for key, old in old_refs.items():
            if key in changed and old != changed[key]:
                after[f"{key}_changed"] = True
        await write_audit(db, _event(ctx, auth, "UPDATE", account, before=before, after=after))
        if VALUED_BY & set(changed):
            await queue_client(db, client_id)
    if commit:
        await db.commit()
    return await get_account(db, account_id)


async def delete_account(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    account_id: uuid.UUID,
    *,
    reason: str,
    expected_version: int | None,
) -> None:
    """Soft delete with a reason (Admin). The row and its Account Code stay, so the Admin
    restore screen (§22.5) can bring it back."""
    await _lock_user(db, auth.user.id)
    client_id = await _account_client(db, account_id)
    await _live_client(db, client_id, lock=True, missing="Account not found.")
    account = await _load_for_change(db, account_id)
    _check_version(account, expected_version)
    # An investment saved at the same moment holds a key share on this account: counted here.
    investments = await db.scalar(
        select(func.count())
        .select_from(ClientInvestment)
        .where(ClientInvestment.account_id == account_id, ClientInvestment.is_deleted.is_(False))
    )
    if investments:
        raise AppError(
            409,
            f"This account still has {investments} client investment"
            f"{'s' if investments != 1 else ''}. Delete them first.",
            [{"code": "HAS_INVESTMENTS"}],
        )
    # Holdings are written under a client lock that waits for this one, so none slip in.
    holdings = await db.scalar(
        select(func.count())
        .select_from(Snapshot)
        .where(
            Snapshot.account_id == account_id,
            Snapshot.status == "current",
            Snapshot.line_count > 0,
            Snapshot.is_deleted.is_(False),
        )
    )
    if holdings:
        raise AppError(
            409,
            "This account has holdings, so it cannot be deleted. "
            + ("It is already closed." if account.status == "closed" else "Close it instead."),
            [{"code": "HAS_HOLDINGS"}],
        )
    before = account_summary(account)
    account.is_deleted = True
    account.deleted_at = _now()
    account.deleted_by = auth.user.id
    account.deleted_reason = reason
    account.data_version += 1
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "DELETE", account, before=before, after=account_summary(account),
               reason=reason),
    )  # fmt: skip
    await queue_client(db, account.client_id)
    await db.commit()


def account_view(row: AccountRow, *, full_ref: bool) -> dict[str, Any]:
    a = row.account
    return {
        "id": str(a.id),
        "clientId": str(a.client_id),
        "clientCode": row.client.client_code,
        "holderId": str(a.holder_id),
        "holderCode": row.holder.holder_code,
        "holderName": row.holder.name,
        "productId": str(a.product_id) if a.product_id else None,
        "productName": row.product.name if row.product else None,
        "accountCode": a.account_code,
        "label": a.label,
        "accountType": a.account_type,
        "provider": a.provider,
        "externalRef": a.external_ref if full_ref else mask_ref(a.external_ref),
        "depository": a.depository,
        "dpId": a.dp_id if full_ref else mask_ref(a.dp_id),
        "currency": a.currency,
        "isAdvised": a.is_advised,
        "sleeve": a.sleeve,
        "status": a.status,
        "openedOn": a.opened_on.isoformat() if a.opened_on else None,
        "closedOn": a.closed_on.isoformat() if a.closed_on else None,
        "notes": a.notes,
        "dataVersion": a.data_version,
        "createdAt": a.created_at.isoformat(),
        "updatedAt": a.updated_at.isoformat() if a.updated_at else None,
    }
