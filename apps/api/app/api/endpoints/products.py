"""Products, client investments and fee terms (PLAN.md M8, §15 screens 8 and 6, §17.2).

Read: every role. Products and a product's default fees: Admin. Client investments and the
fee terms of an investment: Analyst and Admin. Fee terms are append-only: a change adds a row
effective from a date and closes the previous one.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Request
from pydantic import Field

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import (
    OUT,
    ApiModel,
    Envelope,
    FeeScheduleOut,
    InvestmentOut,
    ProductNavOut,
    ProductOut,
)
from app.core.envelope import ok
from app.services import fees, investments, products
from app.services.clients import parse_if_match

router = APIRouter(tags=["products"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
ProductIfMatch = Annotated[str | None, Header(description="The product's dataVersion")]
InvestmentIfMatch = Annotated[str | None, Header(description="The investment's dataVersion")]

BusinessLine = Literal["ria", "pms", "outer_pms"]
ProductType = Literal["pms", "offshore_fund", "aif", "mf", "advisory", "other"]
ProductStatus = Literal["active", "closed"]
InvestmentStatus = Literal["committed", "active", "redeemed"]
FeeParty = Literal["product_manager", "crest"]
Crystallisation = Literal["annual", "on_exit"]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(max_length=2000)]
Currency = Annotated[str, Field(pattern=r"^[A-Za-z]{3}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=4)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=9, decimal_places=4)]
Reason = Annotated[str, Field(min_length=3, max_length=1000)]


class ProductCreateBody(ApiModel):
    name: Name
    business_line: BusinessLine
    product_type: ProductType
    manager: Name | None = None
    mandate: Text | None = None
    currency: Currency = "INR"
    inception_date: date | None = None
    status: ProductStatus = "active"


class ProductUpdateBody(ApiModel):
    """Only the fields sent change; send null to clear an optional field."""

    name: Name | None = None
    business_line: BusinessLine | None = None
    product_type: ProductType | None = None
    manager: Name | None = None
    mandate: Text | None = None
    currency: Currency | None = None
    inception_date: date | None = None
    benchmark_id: uuid.UUID | None = None
    status: ProductStatus | None = None


class ProductDeleteBody(ApiModel):
    reason: Reason


class InvestmentCreateBody(ApiModel):
    product_id: uuid.UUID
    start_date: date
    end_date: date | None = None
    committed_amount: Money | None = None
    subscribed_amount: Money | None = None
    currency: Currency = "INR"
    status: InvestmentStatus = "active"


class InvestmentUpdateBody(ApiModel):
    """Only the fields sent change; the account and the product do not."""

    start_date: date | None = None
    end_date: date | None = None
    committed_amount: Money | None = None
    subscribed_amount: Money | None = None
    currency: Currency | None = None
    status: InvestmentStatus | None = None


class NavBody(ApiModel):
    nav_date: date
    nav: Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=8)]


class FeeBody(ApiModel):
    """New terms effective from a date. Send what applies; a field left out is blank."""

    fee_party: FeeParty
    operation_fee_pct: Percent | None = None
    management_fee_pct: Percent | None = None
    performance_fee_pct: Percent | None = None
    hurdle_pct: Percent | None = None
    high_water_mark: bool = False
    catch_up: bool = False
    crystallisation: Crystallisation | None = None
    effective_from: date
    notes: Text | None = None


class InvestmentFeeBody(FeeBody):
    investment_id: uuid.UUID


def _text(value: str | None) -> str | None:
    return value.strip() or None if value is not None else None


def _terms(body: FeeBody) -> dict[str, Any]:
    return {
        "fee_party": body.fee_party,
        "operation_fee_pct": body.operation_fee_pct,
        "management_fee_pct": body.management_fee_pct,
        "performance_fee_pct": body.performance_fee_pct,
        "hurdle_pct": body.hurdle_pct,
        "high_water_mark": body.high_water_mark,
        "catch_up": body.catch_up,
        "crystallisation": body.crystallisation,
        "effective_from": body.effective_from,
        "notes": _text(body.notes),
    }


# --- Products --------------------------------------------------------------------------------


@router.get("/products", response_model=Envelope[list[ProductOut]], **OUT)
async def list_products(auth: Reader, db: DbSession) -> Any:
    rows = await products.list_products(db)
    use = await products.usage(db, [p.id for p in rows])
    return ok([products.product_view(p, use[p.id]) for p in rows])


@router.post("/products", status_code=201, response_model=Envelope[ProductOut], **OUT)
async def create_product(
    body: ProductCreateBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    product = await products.create_product(
        db, request_info(request), auth,
        name=body.name.strip(),
        business_line=body.business_line,
        product_type=body.product_type,
        manager=_text(body.manager),
        mandate=_text(body.mandate),
        currency=body.currency.upper(),
        inception_date=body.inception_date,
        status=body.status,
    )  # fmt: skip
    return ok(products.product_view(product), f"Product {product.name} added.")


@router.get("/products/{product_id}", response_model=Envelope[ProductOut], **OUT)
async def get_product(product_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    product = await products.get_product(db, product_id)
    use = await products.usage(db, [product.id])
    return ok(products.product_view(product, use[product.id]))


@router.put("/products/{product_id}", response_model=Envelope[ProductOut], **OUT)
async def update_product(
    product_id: uuid.UUID,
    body: ProductUpdateBody,
    auth: Admin,
    request: Request,
    db: DbSession,
    if_match: ProductIfMatch = None,
) -> Any:
    changes: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if isinstance(changes.get("name"), str):
        changes["name"] = changes["name"].strip() or None  # blank is refused as required
    for name in ("manager", "mandate"):
        if name in changes:
            changes[name] = _text(changes[name])
    if isinstance(changes.get("currency"), str):
        changes["currency"] = changes["currency"].upper()
    product = await products.update_product(
        db, request_info(request), auth, product_id, changes,
        expected_version=parse_if_match(if_match, "product"),
    )  # fmt: skip
    use = await products.usage(db, [product.id])
    return ok(products.product_view(product, use[product.id]), "Product updated.")


@router.delete("/products/{product_id}", response_model=Envelope[None], **OUT)
async def delete_product(
    product_id: uuid.UUID,
    body: ProductDeleteBody,
    auth: Admin,
    request: Request,
    db: DbSession,
    if_match: ProductIfMatch = None,
) -> Any:
    await products.delete_product(
        db, request_info(request), auth, product_id,
        reason=body.reason.strip(), expected_version=parse_if_match(if_match, "product"),
    )  # fmt: skip
    return ok(None, "Product deleted.")


@router.get(
    "/products/{product_id}/fee-schedules", response_model=Envelope[list[FeeScheduleOut]], **OUT
)
async def list_product_fees(product_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    await products.get_product(db, product_id)
    rows = await fees.list_fees(db, "product_default", [product_id])
    return ok([fees.fee_view(r) for r in rows])


@router.post(
    "/products/{product_id}/fee-schedules",
    status_code=201,
    response_model=Envelope[FeeScheduleOut],
    **OUT,
)
async def add_product_fees(
    product_id: uuid.UUID, body: FeeBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    row = await products.add_default_fees(
        db, request_info(request), auth, product_id, **_terms(body)
    )
    return ok(fees.fee_view(row), "Fee terms added.")


@router.get("/products/{product_id}/navs", response_model=Envelope[list[ProductNavOut]], **OUT)
async def list_navs(product_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    rows = await products.list_navs(db, product_id)
    return ok([products.nav_view(r) for r in rows])


@router.post(
    "/products/{product_id}/navs",
    status_code=201,
    response_model=Envelope[ProductNavOut],
    **OUT,
)
async def save_nav(
    product_id: uuid.UUID, body: NavBody, auth: Writer, request: Request, db: DbSession
) -> Any:
    row = await products.save_nav(
        db, request_info(request), auth, product_id, nav_date=body.nav_date, nav=body.nav
    )
    return ok(products.nav_view(row), "NAV saved.")


# --- Client investments and their fee terms --------------------------------------------------


@router.get(
    "/accounts/{account_id}/investments", response_model=Envelope[list[InvestmentOut]], **OUT
)
async def list_investments(account_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    rows = await investments.list_investments(db, account_id)
    return ok([investments.investment_view(r) for r in rows])


@router.post(
    "/accounts/{account_id}/investments",
    status_code=201,
    response_model=Envelope[InvestmentOut],
    **OUT,
)
async def create_investment(
    account_id: uuid.UUID,
    body: InvestmentCreateBody,
    auth: Writer,
    request: Request,
    db: DbSession,
) -> Any:
    row = await investments.create_investment(
        db, request_info(request), auth, account_id,
        product_id=body.product_id,
        start_date=body.start_date,
        end_date=body.end_date,
        committed_amount=body.committed_amount,
        subscribed_amount=body.subscribed_amount,
        currency=body.currency.upper(),
        status=body.status,
    )  # fmt: skip
    return ok(investments.investment_view(row), f"Investment in {row.product.name} added.")


@router.put("/investments/{investment_id}", response_model=Envelope[InvestmentOut], **OUT)
async def update_investment(
    investment_id: uuid.UUID,
    body: InvestmentUpdateBody,
    auth: Writer,
    request: Request,
    db: DbSession,
    if_match: InvestmentIfMatch = None,
) -> Any:
    changes: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if isinstance(changes.get("currency"), str):
        changes["currency"] = changes["currency"].upper()
    row = await investments.update_investment(
        db, request_info(request), auth, investment_id, changes,
        expected_version=parse_if_match(if_match, "investment"),
    )  # fmt: skip
    return ok(investments.investment_view(row), "Investment updated.")


@router.delete("/investments/{investment_id}", response_model=Envelope[None], **OUT)
async def delete_investment(
    investment_id: uuid.UUID,
    body: ProductDeleteBody,
    auth: Writer,
    request: Request,
    db: DbSession,
    if_match: InvestmentIfMatch = None,
) -> Any:
    await investments.delete_investment(
        db, request_info(request), auth, investment_id,
        reason=body.reason.strip(), expected_version=parse_if_match(if_match, "investment"),
    )  # fmt: skip
    return ok(None, "Investment deleted.")


@router.get(
    "/accounts/{account_id}/fee-schedules", response_model=Envelope[list[FeeScheduleOut]], **OUT
)
async def list_account_fees(account_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    rows = await investments.list_account_fees(db, account_id)
    return ok([fees.fee_view(r) for r in rows])


@router.post(
    "/accounts/{account_id}/fee-schedules",
    status_code=201,
    response_model=Envelope[FeeScheduleOut],
    **OUT,
)
async def add_account_fees(
    account_id: uuid.UUID,
    body: InvestmentFeeBody,
    auth: Writer,
    request: Request,
    db: DbSession,
) -> Any:
    row = await investments.add_investment_fees(
        db, request_info(request), auth, account_id,
        investment_id=body.investment_id,
        approved=auth.role == Role.ADMIN,
        **_terms(body),
    )  # fmt: skip
    return ok(fees.fee_view(row), "Fee terms added.")


# --- CREST's fee for a client -----------------------------------------------------------------


@router.get(
    "/clients/{client_id}/fee-schedules", response_model=Envelope[list[FeeScheduleOut]], **OUT
)
async def list_client_fees(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    rows = await investments.list_client_fees(db, client_id)
    return ok([fees.fee_view(r) for r in rows])


@router.post(
    "/clients/{client_id}/fee-schedules",
    status_code=201,
    response_model=Envelope[FeeScheduleOut],
    **OUT,
)
async def add_client_fees(
    client_id: uuid.UUID, body: FeeBody, auth: Writer, request: Request, db: DbSession
) -> Any:
    row = await investments.add_client_fees(
        db, request_info(request), auth, client_id,
        approved=auth.role == Role.ADMIN, **_terms(body),
    )  # fmt: skip
    return ok(fees.fee_view(row), "Fee terms added.")
