"""Instruments and their aliases (PLAN.md M6, §15 screen 9, §17.2).

Every role reads. An Admin creates, edits, verifies, merges and manages aliases.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from pydantic import Field

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import (
    OUT,
    ApiModel,
    Envelope,
    InstrumentAliasOut,
    InstrumentDetailOut,
    InstrumentOut,
)
from app.core.envelope import ok
from app.services import instruments as service
from app.services.clients import parse_if_match

router = APIRouter(prefix="/instruments", tags=["instruments"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
IfMatch = Annotated[str | None, Header(description="The instrument's dataVersion")]

AssetClass = Literal[
    "equity", "unlisted_equity", "mutual_fund", "etf", "reit", "invit", "us_equity",
    "offshore_fund", "aif", "bond", "fd", "nps", "cash", "payable", "structured", "other",
]  # fmt: skip
Status = Literal["active", "unverified", "delisted"]
FilterStatus = Literal["active", "unverified", "delisted", "merged"]
AliasType = Literal["name", "symbol", "scheme_code", "old_name", "ticker"]
Name = Annotated[str, Field(min_length=1, max_length=300)]
Short = Annotated[str, Field(max_length=300)]
Isin = Annotated[str, Field(pattern=r"^[A-Za-z]{2}[A-Za-z0-9]{9}[0-9]$")]
Code = Annotated[str, Field(max_length=50)]
Country = Annotated[str, Field(pattern=r"^[A-Za-z]{2}$")]
Currency = Annotated[str, Field(pattern=r"^[A-Za-z]{3}$")]
Ratio = Annotated[Decimal, Field(ge=0, lt=1000, max_digits=9, decimal_places=6)]
Reason = Annotated[str, Field(min_length=3, max_length=1000)]


class InstrumentCreateBody(ApiModel):
    isin: Isin | None = None
    name: Name
    short_name: Short | None = None
    asset_class: AssetClass
    sub_class: Short | None = None
    nse_symbol: Code | None = None
    bse_code: Code | None = None
    amfi_code: Code | None = None
    ticker: Code | None = None
    exchange: Code | None = None
    country: Country = "IN"
    currency: Currency = "INR"
    sector: Short | None = None
    crest_sector: Short | None = None
    mf_category: Short | None = None
    fund_house: Short | None = None
    plan: Literal["direct", "regular"] | None = None
    option: Literal["growth", "idcw"] | None = None
    expense_ratio: Ratio | None = None
    status: Status = "active"


class InstrumentUpdateBody(ApiModel):
    """Only the fields sent change; send null to clear an optional field."""

    isin: Isin | None = None
    name: Name | None = None
    short_name: Short | None = None
    asset_class: AssetClass | None = None
    sub_class: Short | None = None
    nse_symbol: Code | None = None
    bse_code: Code | None = None
    amfi_code: Code | None = None
    ticker: Code | None = None
    exchange: Code | None = None
    country: Country | None = None
    currency: Currency | None = None
    sector: Short | None = None
    crest_sector: Short | None = None
    mf_category: Short | None = None
    fund_house: Short | None = None
    plan: Literal["direct", "regular"] | None = None
    option: Literal["growth", "idcw"] | None = None
    expense_ratio: Ratio | None = None
    status: Status | None = None


class MergeBody(ApiModel):
    target_id: uuid.UUID
    reason: Reason


class AliasBody(ApiModel):
    alias: Name
    alias_type: AliasType = "name"


async def _detail(db: DbSession, instrument_id: uuid.UUID) -> dict[str, Any]:
    instrument = await service.get_instrument(db, instrument_id)
    target = (
        await service.get_instrument(db, instrument.merged_into_id)
        if instrument.merged_into_id
        else None
    )
    aliases = await service.list_aliases(db, instrument_id)
    return {
        **service.instrument_view(instrument, target),
        "aliases": [service.alias_view(a) for a in aliases],
    }


@router.get("", response_model=Envelope[list[InstrumentOut]], **OUT)
async def list_instruments(
    auth: Reader,
    db: DbSession,
    q: Annotated[
        str | None, Query(max_length=200, description="Name, ISIN, symbol or code")
    ] = None,
    status: FilterStatus | None = None,
    asset_class: AssetClass | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    result = await service.list_instruments(
        db, q=q, status=status, asset_class=asset_class, page=page, page_size=page_size
    )
    return ok(
        [service.instrument_view(i) for i in result.rows],
        meta={"page": page, "pageSize": page_size, "total": result.total},
    )


@router.post("", status_code=201, response_model=Envelope[InstrumentDetailOut], **OUT)
async def create_instrument(
    body: InstrumentCreateBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    instrument = await service.create_instrument(db, request_info(request), auth, body.model_dump())
    return ok(await _detail(db, instrument.id), f"Instrument {instrument.name} added.")


@router.get("/{instrument_id}", response_model=Envelope[InstrumentDetailOut], **OUT)
async def get_instrument(instrument_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await _detail(db, instrument_id))


@router.put("/{instrument_id}", response_model=Envelope[InstrumentDetailOut], **OUT)
async def update_instrument(
    instrument_id: uuid.UUID,
    body: InstrumentUpdateBody,
    auth: Admin,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    changes: dict[str, Any] = {n: getattr(body, n) for n in body.model_fields_set}
    await service.update_instrument(
        db, request_info(request), auth, instrument_id, changes,
        expected_version=parse_if_match(if_match, "instrument"),
    )  # fmt: skip
    return ok(await _detail(db, instrument_id), "Instrument updated.")


@router.post("/{instrument_id}/merge", response_model=Envelope[InstrumentDetailOut], **OUT)
async def merge_instrument(
    instrument_id: uuid.UUID, body: MergeBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    """Merge this instrument into `targetId`. Returns the target."""
    target = await service.merge_instruments(
        db, request_info(request), auth, instrument_id, body.target_id, reason=body.reason.strip()
    )
    return ok(await _detail(db, target.id), "Instruments merged.")


@router.get("/{instrument_id}/aliases", response_model=Envelope[list[InstrumentAliasOut]], **OUT)
async def list_aliases(instrument_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    await service.get_instrument(db, instrument_id)
    return ok([service.alias_view(a) for a in await service.list_aliases(db, instrument_id)])


@router.post(
    "/{instrument_id}/aliases",
    status_code=201,
    response_model=Envelope[InstrumentAliasOut],
    **OUT,
)
async def add_alias(
    instrument_id: uuid.UUID, body: AliasBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    row = await service.add_alias(
        db, request_info(request), auth, instrument_id, alias=body.alias,
        alias_type=body.alias_type,
    )  # fmt: skip
    return ok(service.alias_view(row), "Alias added.")


@router.delete("/{instrument_id}/aliases/{alias_id}", response_model=Envelope[None], **OUT)
async def delete_alias(
    instrument_id: uuid.UUID, alias_id: uuid.UUID, auth: Admin, request: Request, db: DbSession
) -> Any:
    await service.delete_alias(db, request_info(request), auth, instrument_id, alias_id)
    return ok(None, "Alias removed.")
