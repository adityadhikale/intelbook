"""Clients (PLAN.md v1.6 M2, §15 screens 4 and 5, §16, §17.2).

Read: every role. Create and update: Analyst and Admin. Soft delete: Admin, with a reason.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from pydantic import Field

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, ApiModel, ClientOut, Envelope, PersonOut
from app.core.envelope import ok
from app.services import clients as service

router = APIRouter(prefix="/clients", tags=["clients"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
IfMatch = Annotated[str | None, Header(description="The client's dataVersion")]

ClientType = Literal["family", "individual", "corporate", "trust"]
ClientStatus = Literal["prospect", "active", "paused", "closed"]
RiskProfile = Literal["conservative", "moderate", "balanced", "growth", "aggressive"]
BusinessLineName = Literal["ria", "pms", "outer_pms"]
Category = Literal["individual", "non_individual", "nri"]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Notes = Annotated[str, Field(max_length=2000)]  # as in the template (§9.3)
Reason = Annotated[str, Field(min_length=3, max_length=1000)]


class BusinessLineIn(ApiModel):
    """RIA: individual or non_individual. PMS: also nri. Outer PMS: no category."""

    business_line: BusinessLineName
    category: Category | None = None


BusinessLines = Annotated[list[BusinessLineIn], Field(min_length=1, max_length=3)]


class ClientCreateBody(ApiModel):
    # Leave out to get the next free Client ID; enter one for an existing client.
    client_code: Annotated[str, Field(min_length=1, max_length=20)] | None = None
    name: Name
    client_type: ClientType
    status: ClientStatus = "prospect"
    onboarding_date: date | None = None
    relationship_manager_id: uuid.UUID | None = None
    risk_profile: RiskProfile | None = None
    notes: Notes | None = None
    business_lines: BusinessLines


class ClientUpdateBody(ApiModel):
    """Only the fields sent change; send null to clear an optional field. `businessLines`,
    when sent, is the client's whole set of lines."""

    name: Name | None = None
    client_type: ClientType | None = None
    status: ClientStatus | None = None
    onboarding_date: date | None = None
    relationship_manager_id: uuid.UUID | None = None
    risk_profile: RiskProfile | None = None
    default_benchmark_id: uuid.UUID | None = None
    notes: Notes | None = None
    business_lines: BusinessLines | None = None


class ClientDeleteBody(ApiModel):
    reason: Reason


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def _lines(value: list[BusinessLineIn]) -> service.Lines:
    return service.validate_lines((v.business_line, v.category) for v in value)


def client_view(row: service.ClientRow) -> dict[str, Any]:
    c, rm = row.client, row.manager
    return {
        "id": str(c.id),
        "clientCode": c.client_code,
        "name": c.name,
        "clientType": c.client_type,
        "status": c.status,
        "onboardingDate": c.onboarding_date.isoformat() if c.onboarding_date else None,
        "relationshipManager": {"id": str(rm.id), "fullName": rm.full_name} if rm else None,
        "riskProfile": c.risk_profile,
        "defaultBenchmarkId": str(c.default_benchmark_id) if c.default_benchmark_id else None,
        "notes": c.notes,
        "businessLines": [
            {"businessLine": line.business_line, "category": line.category} for line in row.lines
        ],
        "dataVersion": c.data_version,
        "createdAt": c.created_at.isoformat(),
        "updatedAt": c.updated_at.isoformat() if c.updated_at else None,
    }


@router.get("", response_model=Envelope[list[ClientOut]], **OUT)
async def list_clients(
    auth: Reader,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=200, description="Name or Client ID")] = None,
    status: ClientStatus | None = None,
    business_line: BusinessLineName | None = None,
    rm_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    sort: Annotated[str | None, Query(max_length=100, description="e.g. name,-updated_at")] = None,
) -> Any:
    result = await service.list_clients(
        db, q=q, status=status, business_line=business_line, rm_id=rm_id,
        page=page, page_size=page_size, sort=sort,
    )  # fmt: skip
    return ok(
        [client_view(row) for row in result.rows],
        meta={"page": page, "pageSize": page_size, "total": result.total},
    )


@router.post("", status_code=201, response_model=Envelope[ClientOut], **OUT)
async def create_client(
    body: ClientCreateBody, auth: Writer, request: Request, db: DbSession
) -> Any:
    row = await service.create_client(
        db, request_info(request), auth,
        client_code=body.client_code,
        name=body.name.strip(),
        client_type=body.client_type,
        status=body.status,
        onboarding_date=body.onboarding_date,
        relationship_manager_id=body.relationship_manager_id,
        risk_profile=body.risk_profile,
        notes=_blank_to_none(body.notes),
        business_lines=_lines(body.business_lines),
    )  # fmt: skip
    return ok(client_view(row), f"Client {row.client.client_code} created.")


# Declared before /{client_id}. Names only, for the relationship manager picker.
@router.get("/relationship-managers", response_model=Envelope[list[PersonOut]], **OUT)
async def relationship_managers(auth: Writer, db: DbSession) -> Any:
    people = await service.relationship_managers(db)
    return ok([{"id": str(u.id), "fullName": u.full_name} for u in people])


@router.get("/{client_id}", response_model=Envelope[ClientOut], **OUT)
async def get_client(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(client_view(await service.get_client(db, client_id)))


@router.put("/{client_id}", response_model=Envelope[ClientOut], **OUT)
async def update_client(
    client_id: uuid.UUID,
    body: ClientUpdateBody,
    auth: Writer,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    changes: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if isinstance(changes.get("name"), str):
        changes["name"] = changes["name"].strip() or None  # blank is refused as required
    if "notes" in changes:
        changes["notes"] = _blank_to_none(changes["notes"])
    if changes.get("business_lines") is not None:
        changes["business_lines"] = _lines(changes["business_lines"])
    row = await service.update_client(
        db, request_info(request), auth, client_id, changes,
        expected_version=service.parse_if_match(if_match),
    )  # fmt: skip
    return ok(client_view(row), "Client updated.")


@router.delete("/{client_id}", response_model=Envelope[None], **OUT)
async def delete_client(
    client_id: uuid.UUID,
    body: ClientDeleteBody,
    auth: Admin,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    await service.delete_client(
        db, request_info(request), auth, client_id,
        reason=body.reason.strip(), expected_version=service.parse_if_match(if_match),
    )  # fmt: skip
    return ok(None, "Client deleted.")
