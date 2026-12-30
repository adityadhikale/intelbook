"""Products (PLAN.md M8, §17.2): CREST's products, with their default fee terms.

Read: every role. Create, update, delete: Admin. A product that accounts or client
investments still use cannot be deleted. Every change is audited in the same transaction and
moves the product's data_version on (If-Match, §17.1).

Lock order for everything that touches a product: the editor (user), then the client where
there is one, the account, then the product. A change to a product takes it FOR UPDATE; the
accounts and investments that point at it take a key share.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.product import ClientInvestment, Product, ProductNav
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import _constraint, _lock_user, check_benchmark
from app.services.portfolio import today_ist
from app.template.validate import product_key, written_cleanly

logger = logging.getLogger("intelbook.products")

EDITABLE = (
    "name", "business_line", "product_type", "manager", "mandate", "currency",
    "inception_date", "benchmark_id", "status",
)  # fmt: skip
REQUIRED = frozenset({"name", "business_line", "product_type", "currency", "status"})
API_FIELD = {
    "business_line": "businessLine", "product_type": "productType",
    "inception_date": "inceptionDate", "benchmark_id": "benchmarkId",
}  # fmt: skip
NAME_CONSTRAINT = "uq_ib_products_name_live"


def _now() -> datetime:
    return datetime.now(UTC)


def invalid(message: str, name: str, code: str = "INVALID") -> AppError:
    return AppError(400, message, [{"code": code, "field": API_FIELD.get(name, name)}])


def product_summary(product: Product) -> dict[str, Any]:
    return {
        "name": product.name,
        "business_line": product.business_line,
        "product_type": product.product_type,
        "manager": product.manager,
        "mandate": product.mandate,
        "currency": product.currency,
        "inception_date": product.inception_date,
        "benchmark_id": product.benchmark_id,
        "status": product.status,
        "data_version": product.data_version,
    }


def _event(
    ctx: RequestInfo,
    auth: AuthContext,
    event_type: str,
    product: Product,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        entity_type="product",
        entity_id=product.id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        before_state=before,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def _duplicate_name(name: str) -> AppError:
    return AppError(
        409,
        f"A product named {name} already exists.",
        [{"code": "DUPLICATE", "field": "name"}],
    )


async def by_key(db: AsyncSession) -> dict[str, Product]:
    """The product a cell of the template means, by `product_key`: for the review and the
    commit alike. Two older names may still share a key: the one written cleanly wins, then
    the older one."""
    out: dict[str, Product] = {}
    rows = await db.execute(
        select(Product)
        .where(Product.is_deleted.is_(False))
        .order_by(Product.created_at, Product.id)
    )
    for product in rows.scalars():
        key = product_key(product.name)
        if key not in out or (written_cleanly(product.name) and not written_cleanly(out[key].name)):
            out[key] = product
    return out


async def same_name(db: AsyncSession, name: str, *, but: uuid.UUID | None = None) -> str | None:
    """The live product, other than `but`, whose name differs from `name` at most in capitals
    and spacing: a template could not tell the two apart."""
    rows = await db.execute(
        select(Product.name).where(Product.is_deleted.is_(False), Product.id != but)
        if but is not None
        else select(Product.name).where(Product.is_deleted.is_(False))
    )
    key = product_key(name)
    return next((n for n in rows.scalars() if product_key(n) == key), None)


async def list_products(db: AsyncSession) -> list[Product]:
    rows = await db.execute(
        select(Product)
        .where(Product.is_deleted.is_(False))
        .order_by(Product.business_line, Product.name)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def get_product(db: AsyncSession, product_id: uuid.UUID, *, lock: bool = False) -> Product:
    query = select(Product).where(Product.id == product_id, Product.is_deleted.is_(False))
    if lock:
        # Key share: a product soft delete (FOR UPDATE) waits until this change commits.
        query = query.with_for_update(key_share=True)
    product = (
        await db.execute(query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if product is None:
        raise AppError(404, "Product not found.")
    return product


async def create_product(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    *,
    name: str,
    business_line: str,
    product_type: str,
    manager: str | None,
    mandate: str | None,
    currency: str,
    inception_date: date | None,
    status: str,
) -> Product:
    if not name:
        raise invalid("This field is required.", "name", "REQUIRED")
    await _lock_user(db, auth.user.id)
    if (taken := await same_name(db, name)) is not None:
        raise _duplicate_name(taken)
    product = Product(
        id=uuid.uuid4(),
        name=name,
        business_line=business_line,
        product_type=product_type,
        manager=manager,
        mandate=mandate,
        currency=currency,
        inception_date=inception_date,
        status=status,
        data_version=0,
        is_deleted=False,
        created_by=auth.user.id,
    )
    db.add(product)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _constraint(exc) == NAME_CONSTRAINT:
            raise _duplicate_name(name) from exc
        raise
    await db.refresh(product)
    await write_audit(db, _event(ctx, auth, "CREATE", product, after=product_summary(product)))
    await db.commit()
    return product


async def _load_for_change(db: AsyncSession, product_id: uuid.UUID) -> Product:
    product = (
        await db.execute(
            select(Product)
            .where(Product.id == product_id, Product.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if product is None:
        raise AppError(404, "Product not found.")
    return product


def _check_version(product: Product, expected: int | None) -> None:
    if expected is not None and expected != product.data_version:
        raise AppError(
            409,
            "This product was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {product.data_version}"}],
        )


async def update_product(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    product_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    expected_version: int | None,
) -> Product:
    """`changes` holds only the fields sent; a nullable field sent as null is cleared."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise AppError(400, f"These fields cannot be changed: {', '.join(sorted(unknown))}.")
    for name in REQUIRED & set(changes):
        if changes[name] is None:
            raise invalid("This field is required.", name, "REQUIRED")
    await _lock_user(db, auth.user.id)
    product = await _load_for_change(db, product_id)
    _check_version(product, expected_version)
    await check_benchmark(db, changes.get("benchmark_id"), "benchmarkId")
    before = product_summary(product)
    changed = {k: v for k, v in changes.items() if getattr(product, k) != v}
    if "name" in changed and (taken := await same_name(db, changed["name"], but=product.id)):
        raise _duplicate_name(taken)
    if changed:
        for key, value in changed.items():
            setattr(product, key, value)
        product.data_version += 1
        product.updated_at = _now()
        product.updated_by = auth.user.id
        name = product.name
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            if _constraint(exc) == NAME_CONSTRAINT:
                raise _duplicate_name(name) from exc
            raise
        await write_audit(
            db, _event(ctx, auth, "UPDATE", product, before=before, after=product_summary(product))
        )
    await db.commit()
    return product


async def delete_product(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    product_id: uuid.UUID,
    *,
    reason: str,
    expected_version: int | None,
) -> None:
    """Soft delete with a reason (Admin), refused while live accounts or investments use it."""
    await _lock_user(db, auth.user.id)
    product = await _load_for_change(db, product_id)
    _check_version(product, expected_version)
    # An account or investment saved at the same moment holds a key share on this product,
    # so it is counted here.
    accounts = await db.scalar(
        select(func.count())
        .select_from(Account)
        .where(Account.product_id == product_id, Account.is_deleted.is_(False))
    )
    investments = await db.scalar(
        select(func.count())
        .select_from(ClientInvestment)
        .join(Account, Account.id == ClientInvestment.account_id)
        .where(
            ClientInvestment.product_id == product_id,
            ClientInvestment.is_deleted.is_(False),
            Account.is_deleted.is_(False),
        )
    )
    if accounts or investments:
        raise AppError(
            409,
            f"This product is still used by {accounts or 0} account(s) and "
            f"{investments or 0} client investment(s). Move them first.",
            [{"code": "IN_USE"}],
        )
    before = product_summary(product)
    product.is_deleted = True
    product.deleted_at = _now()
    product.deleted_by = auth.user.id
    product.deleted_reason = reason
    product.data_version += 1
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "DELETE", product, before=before, after=product_summary(product),
               reason=reason),
    )  # fmt: skip
    await db.commit()


@dataclass(frozen=True)
class ProductUse:
    accounts: int
    investments: int


async def usage(db: AsyncSession, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, ProductUse]:
    """How many live accounts and investments use each product (for the list)."""
    account_rows = await db.execute(
        select(Account.product_id, func.count())
        .where(Account.product_id.in_(product_ids), Account.is_deleted.is_(False))
        .group_by(Account.product_id)
    )
    investment_rows = await db.execute(
        select(ClientInvestment.product_id, func.count())
        .where(
            ClientInvestment.product_id.in_(product_ids),
            ClientInvestment.is_deleted.is_(False),
        )
        .group_by(ClientInvestment.product_id)
    )
    accounts = {pid: n for pid, n in account_rows.all()}
    investments = {pid: n for pid, n in investment_rows.all()}
    return {pid: ProductUse(accounts.get(pid, 0), investments.get(pid, 0)) for pid in product_ids}


def product_view(product: Product, use: ProductUse | None = None) -> dict[str, Any]:
    return {
        "id": str(product.id),
        "name": product.name,
        "businessLine": product.business_line,
        "productType": product.product_type,
        "manager": product.manager,
        "mandate": product.mandate,
        "currency": product.currency,
        "inceptionDate": product.inception_date.isoformat() if product.inception_date else None,
        "benchmarkId": str(product.benchmark_id) if product.benchmark_id else None,
        "status": product.status,
        "accountCount": use.accounts if use else 0,
        "investmentCount": use.investments if use else 0,
        "dataVersion": product.data_version,
        "createdAt": product.created_at.isoformat(),
        "updatedAt": product.updated_at.isoformat() if product.updated_at else None,
    }


async def add_default_fees(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, product_id: uuid.UUID, **terms: Any
) -> Any:
    """New default fee terms for a product (Admin). The product is locked FOR UPDATE so two
    changes to its fees are taken one after the other."""
    from app.services import fees  # fees imports this module's error helper

    await _lock_user(db, auth.user.id)
    await _load_for_change(db, product_id)
    return await fees.add_fee_schedule(
        db, ctx, auth, scope="product_default", scope_id=product_id, client_id=None,
        approved=True, **terms,
    )  # fmt: skip


# --- NAV history --------------------------------------------------------------------------------


async def list_navs(db: AsyncSession, product_id: uuid.UUID) -> list[ProductNav]:
    """The product's NAVs, the newest day first."""
    await get_product(db, product_id)
    rows = await db.execute(
        select(ProductNav)
        .where(ProductNav.product_id == product_id, ProductNav.is_deleted.is_(False))
        .order_by(ProductNav.nav_date.desc())
    )
    return list(rows.scalars())


async def save_nav(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    product_id: uuid.UUID,
    *,
    nav_date: date,
    nav: Decimal,
) -> ProductNav:
    """Add the NAV of a day, or correct the one already entered for it."""
    if nav_date > today_ist():
        raise invalid("The date cannot be in the future.", "navDate")
    await _lock_user(db, auth.user.id)
    # FOR UPDATE: two people entering the same day go one after the other.
    product = await _load_for_change(db, product_id)
    row = (
        await db.execute(
            select(ProductNav).where(
                ProductNav.product_id == product.id,
                ProductNav.nav_date == nav_date,
                ProductNav.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    before = None
    if row is None:
        row = ProductNav(
            product_id=product.id, nav_date=nav_date, nav=nav, source="portal",
            created_by=auth.user.id,
        )  # fmt: skip
        db.add(row)
    elif row.nav == nav:
        await db.commit()
        return row
    else:
        before = {"nav_date": nav_date.isoformat(), "nav": str(row.nav)}
        row.nav, row.source = nav, "portal"
        row.updated_at, row.updated_by = _now(), auth.user.id
    await db.flush()
    await write_audit(
        db,
        _event(
            ctx, auth, "UPDATE" if before else "CREATE", product,
            before=before, after={"nav_date": nav_date.isoformat(), "nav": str(nav)},
        ),
    )  # fmt: skip
    await db.commit()
    await db.refresh(row)
    return row


def nav_view(row: ProductNav) -> dict[str, Any]:
    return {
        "navDate": row.nav_date.isoformat(),
        "nav": format(row.nav.normalize(), "f"),
        "source": row.source,
    }
