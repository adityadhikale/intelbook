"""Request and response models for the advisory endpoints (PLAN.md §17)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.api.schemas import ApiModel, OutModel

Priority = Literal["high", "medium", "low"]
ReviewStatus = Literal["open", "discussed", "actioned", "closed"]
ActionStatus = Literal["not_started", "in_progress", "done", "dropped"]
RequestStatus = Literal["open", "pending_client", "received", "closed"]
ViewCode = Literal["buy", "accumulate", "hold", "reduce", "sell", "watch", "avoid"]
PlanStatus = Literal["draft", "active"]
LineStatus = Literal["planned", "in_progress", "deployed", "dropped"]
LineType = Literal["new_money", "switch", "rebalance", "hold"]

Name = Annotated[str, Field(min_length=1, max_length=300)]
Text = Annotated[str, Field(max_length=8000)]
Short = Annotated[str, Field(max_length=300)]
# Trimmed first, so a reason of spaces is refused.
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class ReasonBody(ApiModel):
    reason: Reason


# --- Review notes -------------------------------------------------------------------------


class ReviewNoteCreate(ApiModel):
    theme: Name
    scope: Text | None = None
    observation: Text | None = None
    direction: Text | None = None
    priority: Priority | None = None
    meeting_date: date | None = None
    next_review_date: date | None = None
    status: ReviewStatus = "open"


class ReviewNoteUpdate(ApiModel):
    """Only the fields sent change; send null to clear an optional field."""

    theme: Name | None = None
    scope: Text | None = None
    observation: Text | None = None
    direction: Text | None = None
    priority: Priority | None = None
    meeting_date: date | None = None
    next_review_date: date | None = None
    status: ReviewStatus | None = None
    reason: Reason


class ReviewNoteOut(OutModel):
    id: str
    theme: str
    scope: str | None
    observation: str | None
    direction: str | None
    priority: str | None
    meeting_date: str | None
    next_review_date: str | None
    status: str
    created_at: str
    updated_at: str | None
    from_upload: bool


# --- Action items -------------------------------------------------------------------------


class ActionItemCreate(ApiModel):
    title: Name
    detail: Text | None = None
    review_note_id: uuid.UUID | None = None
    owner_user_id: uuid.UUID | None = None
    owner_text: Short | None = None
    timing: Short | None = None
    due_date: date | None = None
    priority: Priority | None = None
    status: ActionStatus = "not_started"


class ActionItemUpdate(ApiModel):
    title: Name | None = None
    detail: Text | None = None
    review_note_id: uuid.UUID | None = None
    owner_user_id: uuid.UUID | None = None
    owner_text: Short | None = None
    timing: Short | None = None
    due_date: date | None = None
    priority: Priority | None = None
    status: ActionStatus | None = None
    reason: Reason


class ActionItemOut(OutModel):
    id: str
    title: str
    detail: str | None
    review_note_id: str | None
    owner_user_id: str | None
    owner_text: str | None
    owner_name: str | None
    timing: str | None
    due_date: str | None
    priority: str | None
    status: str
    completed_at: str | None
    created_at: str
    updated_at: str | None
    from_upload: bool


# --- Data requests ------------------------------------------------------------------------


class DataRequestCreate(ApiModel):
    item: Name
    requested_on: date | None = None
    due_date: date | None = None
    status: RequestStatus = "open"
    resolved_on: date | None = None


class DataRequestUpdate(ApiModel):
    item: Name | None = None
    requested_on: date | None = None
    due_date: date | None = None
    status: RequestStatus | None = None
    resolved_on: date | None = None
    reason: Reason


class DataRequestOut(OutModel):
    id: str
    item: str
    requested_on: str | None
    due_date: str | None
    status: str
    resolved_on: str | None
    created_at: str
    updated_at: str | None
    from_upload: bool


# --- Reconciliation notes (internal: Analyst and Admin only) ---------------------------------


class ReconciliationNoteCreate(ApiModel):
    topic: Name
    account_id: uuid.UUID | None = None
    related_sheet: Short | None = None
    discrepancy_type: Short | None = None
    note: Annotated[str, Field(min_length=1, max_length=8000)]
    resolution: Text | None = None
    resolved_on: date | None = None


class ReconciliationNoteUpdate(ApiModel):
    topic: Name | None = None
    account_id: uuid.UUID | None = None
    related_sheet: Short | None = None
    discrepancy_type: Short | None = None
    note: Annotated[str, Field(min_length=1, max_length=8000)] | None = None
    resolution: Text | None = None
    resolved_on: date | None = None
    reason: Reason


class ReconciliationNoteOut(OutModel):
    id: str
    topic: str
    account_id: str | None
    account_code: str | None
    related_sheet: str | None
    discrepancy_type: str | None
    note: str
    resolution: str | None
    resolved_on: str | None
    created_at: str
    updated_at: str | None
    from_upload: bool


# --- Allocation plans ---------------------------------------------------------------------


class PlanLineBody(ApiModel):
    product_id: uuid.UUID | None = None
    asset_class: Short | None = None
    holder_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    target_amount_inr: Decimal | None = None
    target_pct: Decimal | None = None
    expected_return_pct: Decimal | None = None
    line_type: LineType | None = None
    deployment_timeline: Short | None = None
    deploy_by_date: date | None = None
    status: LineStatus = "planned"
    notes: Text | None = None


class PlanCreate(ApiModel):
    plan_name: Name
    plan_date: date
    status: PlanStatus = "active"
    notes: Text | None = None
    lines: Annotated[list[PlanLineBody], Field(min_length=1, max_length=500)]


class PlanUpdate(ApiModel):
    """Notes and status change in place. Sending lines replaces them as a whole, as a new
    version, when they differ from the current ones."""

    status: PlanStatus | None = None
    notes: Text | None = None
    lines: Annotated[list[PlanLineBody], Field(min_length=1, max_length=500)] | None = None
    reason: Reason


class PlanLineOut(OutModel):
    id: str
    product_id: str | None
    product_name: str | None
    asset_class: str | None
    holder_id: str | None
    holder_code: str | None
    account_id: str | None
    account_code: str | None
    target_amount_inr: str | None
    target_pct: str | None
    expected_return_pct: str | None
    line_type: str | None
    deployment_timeline: str | None
    deploy_by_date: str | None
    status: str
    notes: str | None


class PlanOut(OutModel):
    id: str
    plan_name: str
    plan_date: str
    version_num: int
    status: str
    notes: str | None
    created_at: str
    updated_at: str | None
    from_upload: bool
    lines: list[PlanLineOut]


# --- Client views --------------------------------------------------------------------------


class ClientViewCreate(ApiModel):
    instrument_id: uuid.UUID
    view: ViewCode
    rationale: Text | None = None
    effective_from: date | None = None


class ClientViewUpdate(ApiModel):
    """A change makes a new view that replaces the current one. Fields not sent stay as they
    were; send a null rationale to clear it."""

    view: ViewCode | None = None
    rationale: Text | None = None
    effective_from: date | None = None
    reason: Reason


class ClientViewOut(OutModel):
    id: str
    instrument_id: str
    instrument_name: str
    isin: str | None
    view: str
    rationale: str | None
    effective_from: str
    superseded_by: str | None
    is_current: bool
    is_removed: bool
    from_upload: bool
    created_at: str
    updated_at: str | None


# --- Firm views ----------------------------------------------------------------------------

Price = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=4)]


class FirmViewCreate(ApiModel):
    instrument_id: uuid.UUID
    view: ViewCode
    conviction: Priority | None = None
    target_price: Price | None = None
    rationale: Text | None = None
    tags: Annotated[list[Short] | None, Field(max_length=50)] = None
    effective_from: date | None = None
    expires_on: date | None = None


class FirmViewUpdate(ApiModel):
    """A change makes a new view that replaces the current one. Fields not sent stay as they
    were; send null to clear an optional one."""

    view: ViewCode | None = None
    conviction: Priority | None = None
    target_price: Price | None = None
    rationale: Text | None = None
    tags: Annotated[list[Short], Field(max_length=50)] | None = None
    effective_from: date | None = None
    expires_on: date | None = None
    reason: Reason


class FirmViewOut(OutModel):
    id: str
    instrument_id: str
    instrument_name: str
    isin: str | None
    asset_class: str
    sector: str | None
    currency: str
    view: str
    conviction: str | None
    target_price: str | None
    latest_price: str | None
    latest_price_date: str | None
    rationale: str | None
    tags: list[str]
    effective_from: str
    expires_on: str | None
    superseded_by: str | None
    is_current: bool
    is_expired: bool
    is_removed: bool
    created_at: str
    created_by_name: str | None


class EffectiveViewOut(OutModel):
    """The view that counts for one instrument of a client, and where it comes from."""

    instrument_id: str
    instrument_name: str
    isin: str | None
    asset_class: str
    held_value: str | None
    view: str | None
    source: Literal["client", "firm"] | None
    effective_from: str | None
    rationale: str | None
    client_view: str | None
    firm_view: str | None
    firm_conviction: str | None
    firm_view_expired: bool
    differs: bool


# --- Boards and history ----------------------------------------------------------------------


class FirmActionOut(OutModel):
    id: str
    client_id: str
    client_code: str
    client_name: str
    title: str
    owner_name: str | None
    due_date: str | None
    timing: str | None
    priority: str | None
    status: str
    overdue: bool


class FirmRequestOut(OutModel):
    id: str
    client_id: str
    client_code: str
    client_name: str
    item: str
    requested_on: str | None
    due_date: str | None
    resolved_on: str | None
    status: str
    overdue: bool


class LineStatusOut(OutModel):
    target: str | None
    from_: Annotated[str, Field(alias="from")]
    to: str


class StatusEventOut(OutModel):
    at: str
    by_name: str | None
    event: str
    from_status: str | None
    to_status: str | None
    version: int | None
    plan_date: str | None
    lines: list[LineStatusOut]
    from_upload: bool
    reason: str | None


# --- Plan against actual -----------------------------------------------------------------------


class LateAccountOut(OutModel):
    account_code: str
    first_date: str


class PlanActualLineOut(OutModel):
    line_id: str
    product_id: str | None
    product_name: str | None
    asset_class: str | None
    holder_name: str | None
    account_code: str | None
    line_type: str | None
    line_status: str
    deploy_by_date: str | None
    deployment_timeline: str | None
    basis: Literal["added", "held"]
    target_amount: str | None
    actual_amount: str | None
    gap_amount: str | None
    target_pct: str | None
    actual_pct: str | None
    held_value: str
    held_pct: str | None
    state: Literal["dropped", "not_started", "partly", "reached", "over", "unknown"]
    overdue: bool
    cost_unknown: bool
    overlaps: bool
    shared_scope: bool
    late_accounts: list[LateAccountOut]


class PlanCountsOut(OutModel):
    lines: int
    reached: int
    partly: int
    not_started: int
    over: int
    unknown: int
    overdue: int


class PlanActualOut(OutModel):
    plan_id: str
    plan_name: str
    plan_date: str
    version_num: int
    status: str
    as_of_date: str
    plan_date_ahead: bool
    advised_total: str
    not_covered_value: str
    counts: PlanCountsOut
    lines: list[PlanActualLineOut]
