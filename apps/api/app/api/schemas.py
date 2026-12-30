"""Request and response models (PLAN.md §17.1, §22.8).

Requests: camelCase JSON, unknown fields refused. Responses: the standard envelope around a
typed `data`, so the OpenAPI schema (and the web app's generated client) knows every field.
Routes declare `response_model=Envelope[...]` with `response_model_exclude_unset=True`, so a
field the endpoint does not set is left out rather than sent as null.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt
from pydantic.alias_generators import to_camel

from app.core.roles import Role


class ApiModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        alias_generator=to_camel,
        populate_by_name=True,
        str_strip_whitespace=False,
    )


class OutModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Envelope[T](OutModel):
    is_success: bool
    message: str
    data: T
    meta: dict[str, Any] | None = None


# Shared route options: leave out fields the endpoint did not set.
OUT: dict[str, Any] = {"response_model_exclude_unset": True}


class Status(OutModel):
    status: str


class UserOut(OutModel):
    id: str
    email: str
    full_name: str
    role: Role
    mfa_enabled: bool


class MeOut(UserOut):
    session_id: str
    permissions: list[str]
    idle_timeout_minutes: int | None = None


class SessionOut(OutModel):
    """A new signed-in session: the access token (the refresh token is in the cookie)."""

    access_token: str
    token_type: str
    expires_at: datetime
    user: UserOut


class SignInOut(OutModel):
    """What the password step leads to: a session, an MFA code step or MFA enrolment.

    Exactly one of: `accessToken` (+ tokenType, expiresAt, user); `mfaRequired` + `mfaTicket`
    (+ expiresAt); `mfaEnrollmentRequired` + `enrollmentTicket` (+ expiresAt).
    """

    access_token: str | None = None
    token_type: str | None = None
    expires_at: datetime | None = None
    user: UserOut | None = None
    mfa_required: bool | None = None
    mfa_ticket: str | None = None
    mfa_enrollment_required: bool | None = None
    enrollment_ticket: str | None = None


class EnrollmentOut(OutModel):
    secret: str
    otpauth_uri: str


class EnrollmentConfirmedOut(OutModel):
    """Recovery codes; with an enrolment ticket also a new session (as in SignInOut)."""

    recovery_codes: list[str]
    access_token: str | None = None
    token_type: str | None = None
    expires_at: datetime | None = None
    user: UserOut | None = None


class OwnSessionOut(OutModel):
    id: str
    created_at: datetime
    last_seen_at: datetime
    ip_address: str | None
    user_agent: str | None
    current: bool


class AdminUserOut(OutModel):
    id: str
    email: str
    full_name: str
    role: Role
    is_active: bool
    mfa_enabled: bool
    invite_pending: bool
    invited_at: datetime | None
    last_login_at: datetime | None
    locked: bool
    created_at: datetime | None
    # Can be permanently deleted here: never accepted the invitation, or not production.
    deletable: bool


class RevokedOut(OutModel):
    sessions_revoked: int


class PersonOut(OutModel):
    id: str
    full_name: str


class BusinessLineOut(OutModel):
    business_line: str
    category: str | None


class ClientOut(OutModel):
    id: str
    client_code: str
    name: str
    client_type: str
    status: str
    onboarding_date: date | None
    relationship_manager: PersonOut | None
    risk_profile: str | None
    default_benchmark_id: str | None = None
    notes: str | None
    business_lines: list[BusinessLineOut]
    # Send back as If-Match on the next change (PLAN.md §17.1).
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class HolderOut(OutModel):
    id: str
    client_id: str
    client_code: str
    holder_code: str
    name: str
    holder_type: str
    relation: str | None
    # "XXXXXX234F": the full PAN only comes from the Admin reveal (PLAN.md §22.4).
    pan_masked: str | None
    date_of_birth: date | None
    tax_status: str | None
    kyc_status: str | None
    notes: str | None
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class PanOut(OutModel):
    pan: str


class AccountOut(OutModel):
    id: str
    client_id: str
    client_code: str
    holder_id: str
    holder_code: str
    holder_name: str
    product_id: str | None
    product_name: str | None
    account_code: str
    label: str | None
    account_type: str
    provider: str
    # The full value for Analyst and Admin; a Viewer sees "XXXX" and the last four (§9.3).
    external_ref: str | None
    depository: str | None
    dp_id: str | None
    currency: str
    is_advised: bool
    sleeve: str | None
    status: str
    opened_on: date | None
    closed_on: date | None
    notes: str | None
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class ProductOut(OutModel):
    id: str
    name: str
    business_line: str
    product_type: str
    manager: str | None
    mandate: str | None
    currency: str
    inception_date: date | None
    benchmark_id: str | None = None
    status: str
    account_count: int
    investment_count: int
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class InvestmentOut(OutModel):
    id: str
    account_id: str
    account_code: str
    client_id: str
    product_id: str
    product_name: str
    start_date: date
    end_date: date | None
    committed_amount: str | None
    subscribed_amount: str | None
    currency: str
    status: str
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class FeeScheduleOut(OutModel):
    id: str
    scope: str
    scope_id: str
    fee_party: str
    operation_fee_pct: str | None
    management_fee_pct: str | None
    performance_fee_pct: str | None
    hurdle_pct: str | None
    high_water_mark: bool
    catch_up: bool
    crystallisation: str | None
    effective_from: date
    effective_to: date | None
    is_current: bool
    approved: bool
    notes: str | None
    created_at: datetime


class InstrumentOut(OutModel):
    id: str
    isin: str | None
    name: str
    short_name: str | None
    asset_class: str
    sub_class: str | None
    nse_symbol: str | None
    bse_code: str | None
    amfi_code: str | None
    ticker: str | None
    exchange: str | None
    country: str
    currency: str
    sector: str | None
    crest_sector: str | None
    mf_category: str | None
    fund_house: str | None
    plan: str | None
    option: str | None
    expense_ratio: str | None
    status: str
    merged_into_id: str | None
    merged_into_name: str | None
    verified_at: datetime | None
    source: str | None
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class InstrumentAliasOut(OutModel):
    id: str
    alias: str
    alias_type: str
    confirmed: bool
    created_at: datetime


class InstrumentDetailOut(InstrumentOut):
    aliases: list[InstrumentAliasOut]


class UploadOut(OutModel):
    id: str
    client_id: str | None
    client_code: str | None
    client_name: str | None
    original_filename: str | None
    file_size: int
    status: str
    template_version: str | None
    row_count: int
    error_count: int
    warning_count: int
    added_count: int
    updated_count: int
    removed_count: int
    missing_count: int
    uploaded_by: str
    uploaded_at: str
    processed_at: str | None
    failure_detail: str | None
    data_version: int
    run: int
    stale_overridden: bool
    expired: bool  # discarded by the nightly job, not by a person


class UploadIssueOut(OutModel):
    id: str
    code: str
    level: str
    sheet_name: str | None
    row_number: int | None
    column_name: str | None
    message: str
    change_id: str | None
    acknowledged: bool


class UploadBatchOut(OutModel):
    """One account on one as-of date, with its totals before and after (in rupees)."""

    id: str
    account_code: str | None
    account_label: str | None
    as_of_date: str | None
    rows_parsed: int
    rows_matched: int
    rows_failed: int
    invested_before: str | None
    invested_after: str | None
    value_before: str | None
    value_after: str | None


class UploadSheetCountsOut(OutModel):
    sheet_name: str
    added: int
    updated: int
    unchanged: int
    removed: int
    missing: int


class UploadIssueCountsOut(OutModel):
    error: int
    decision: int
    warning: int
    info: int


class SnapshotOut(OutModel):
    id: str
    account_id: str
    as_of_date: str
    version_num: int
    status: str
    source: str
    upload_id: str | None
    supersedes_id: str | None
    edit_reason: str | None
    invested_inr: str | None
    market_value_inr: str | None
    line_count: int
    committed_by: str | None
    committed_at: str | None


class SnapshotLineOut(OutModel):
    id: str
    instrument_id: str
    instrument_name: str
    isin: str | None
    asset_class: str
    source_sheet: str | None
    quantity: str
    avg_cost: str | None
    currency: str
    fx_rate: str
    invested_inr: str | None
    market_value_inr: str
    invested_native: str | None
    market_value_native: str
    unrealised_pnl_inr: str | None
    is_advised: bool


class HoldingEditOut(SnapshotOut):
    """The new version after a line was edited, added or removed."""

    line_id: str | None


class SnapshotDetailOut(SnapshotOut):
    lines: list[SnapshotLineOut]


class SnapshotDiffRowOut(OutModel):
    row_key: str
    instrument_id: str
    instrument_name: str
    isin: str | None
    change_type: str
    changed_fields: list[str]
    before: dict[str, str | bool | None] | None
    after: dict[str, str | bool | None] | None


class SnapshotDiffOut(OutModel):
    from_: SnapshotOut = Field(alias="from")
    to: SnapshotOut
    rows: list[SnapshotDiffRowOut]


class UploadBlockerOut(OutModel):
    code: str
    message: str
    count: int


class UploadDiscardIn(ApiModel):
    reason: str | None = None


class UploadBusinessLine(ApiModel):
    """One business line of a client made from an upload; a category except for Outer PMS."""

    business_line: Literal["ria", "pms", "outer_pms"]
    category: Literal["individual", "non_individual", "nri"] | None = None


class UploadNewClientIn(ApiModel):
    business_lines: list[UploadBusinessLine] = Field(min_length=1, max_length=3)


class UploadReviewOut(OutModel):
    batches: list[UploadBatchOut]
    sheets: list[UploadSheetCountsOut]
    issue_counts: UploadIssueCountsOut
    blockers: list[UploadBlockerOut]


class UploadDecisionOut(OutModel):
    action: str
    instrument_id: str | None
    applied: bool


class UploadChangeOut(OutModel):
    id: str
    sheet_name: str
    row_number: int | None
    account_code: str | None
    as_of_date: str | None
    change_type: str
    instrument_name: str | None
    old_values: dict[str, Any] | None
    new_values: dict[str, Any] | None
    changed_fields: list[str]
    matched_instrument_id: str | None
    match_method: str | None
    match_score: str | None
    candidates: list[dict[str, Any]] | None
    decision: UploadDecisionOut | None
    entity_type: str
    natural_key: str | None
    apply_missing: bool


class UploadDecisionIn(ApiModel):
    action: str  # "pick" or "create"
    instrument_id: uuid.UUID | None = None


class UploadMissingIn(ApiModel):
    apply: bool


class UploadAcknowledgeIn(ApiModel):
    code: str


class UploadStaleOverrideIn(ApiModel):
    reason: str


class UploadAcknowledgedOut(OutModel):
    acknowledged: int


# --- Valuation and consolidated holdings (PLAN.md §12, §17) ---


class TotalsOut(OutModel):
    value: str
    invested: str
    unrealised_pnl: str
    return_on_cost_pct: str | None
    lines: int
    lines_without_cost: int


class AdvisedMemoOut(OutModel):
    advised: TotalsOut
    memo: TotalsOut


class BreakdownRowOut(AdvisedMemoOut):
    key: str | None
    label: str


class AccountValuationOut(AdvisedMemoOut):
    account_id: str
    account_code: str
    label: str | None
    account_type: str
    holder_id: str
    holder_name: str
    sleeve: str | None
    is_advised: bool
    as_of_date: str | None
    version_num: int | None
    age_days: int | None
    stale: bool | None
    has_data: bool


class PricingOut(OutModel):
    """How many holding lines are at a market price; the others are at the entered value."""

    lines: int
    priced_lines: int
    stale_lines: int
    lines_to_check: int
    latest_price_date: str | None


class ValuationOut(AdvisedMemoOut):
    client_id: str
    as_of_date: str
    method: str
    pricing: PricingOut
    data_quality: str
    currency: str
    accounts: list[AccountValuationOut]
    by_holder: list[BreakdownRowOut]
    by_sleeve: list[BreakdownRowOut]
    by_asset_class: list[BreakdownRowOut]
    accounts_without_data: list[str]


class PositionAccountOut(OutModel):
    account_id: str
    account_code: str
    holder_id: str
    quantity: str
    avg_cost: str | None
    value: str
    invested: str | None


class PositionOut(OutModel):
    price_date: str | None  # None: every line is at the entered value
    price_stale: bool
    price_to_check: bool
    instrument_id: str
    name: str
    isin: str | None
    asset_class: str
    sector: str | None
    quantity: str
    value: str
    invested: str
    unrealised_pnl: str
    return_on_cost_pct: str | None
    lines_without_cost: int
    account_count: int
    cost_differs_for_holder: bool
    accounts: list[PositionAccountOut]


class TopHoldingOut(OutModel):
    instrument_id: str
    name: str
    value: str
    weight_pct: str | None


class LargestStockOut(OutModel):
    name: str
    weight_pct: str | None


class SectorWeightOut(OutModel):
    sector: str
    value: str
    weight_pct: str | None


class WeightOut(OutModel):
    name: str
    value: str
    weight_pct: str | None


class BreachOut(OutModel):
    """One stock, sector or fund house above the limit set in Admin settings."""

    kind: Literal["stock", "sector", "fund_house"]
    name: str
    weight_pct: str
    limit_pct: str


class ConcentrationOut(OutModel):
    basis: str
    gross_value: str
    top10_pct: str | None
    top10: list[TopHoldingOut]
    largest_stock: LargestStockOut | None
    sectors: list[SectorWeightOut]
    fund_houses: list[WeightOut]
    single_amc_name: str | None
    single_amc_pct: str | None
    funds_without_house: int
    breaches: list[BreachOut]


class ConsolidatedOut(OutModel):
    client_id: str
    as_of_date: str
    method: str
    pricing: PricingOut
    data_quality: str
    currency: str
    advised_total: str
    positions: list[PositionOut]
    overlaps: list[PositionOut]
    memo: list[PositionOut]
    concentration: ConcentrationOut


class LimitsOut(OutModel):
    stock_pct: str | None
    sector_pct: str | None
    fund_house_pct: str | None


class FirmPositionOut(OutModel):
    instrument_id: str
    name: str
    isin: str | None
    asset_class: str
    sector: str | None
    fund_house: str | None
    value: str
    weight_pct: str | None
    clients: int
    accounts: int


class ClientBreachOut(BreachOut):
    client_id: str
    client_code: str
    client_name: str


class FirmConcentrationOut(OutModel):
    as_of_date: str
    basis: str
    gross_value: str
    clients: int
    instruments: int
    limits: LimitsOut
    positions: list[FirmPositionOut]
    sectors: list[WeightOut]
    fund_houses: list[WeightOut]
    funds_without_house: int
    breaches: list[ClientBreachOut]


class InstrumentHolderOut(OutModel):
    client_id: str
    client_code: str
    client_name: str
    account_id: str
    account_code: str
    holder_name: str
    advised: bool
    quantity: str
    value: str
    invested: str | None
    holdings_date: str | None


class InstrumentHoldersOut(OutModel):
    as_of_date: str
    clients: int
    quantity: str
    value: str
    holders: list[InstrumentHolderOut]


# --- Admin: settings and audit log ---------------------------------------------------------


class SettingOut(OutModel):
    key: str
    label: str
    group: str
    description: str | None
    unit: str
    value: bool | int | float
    default: bool | int | float
    editable: bool
    note: str | None
    min: float | None
    max: float | None
    decimals: int
    updated_by_name: str | None
    updated_at: datetime | None


class SettingsIn(ApiModel):
    values: dict[str, StrictInt | StrictFloat] = Field(min_length=1, max_length=50)


class TemplateColumnOut(OutModel):
    sheet: str
    header: str
    # True: its value is kept with the holdings line. False: it is read but not saved yet.
    kept: bool


class TemplateVersionOut(OutModel):
    id: str
    version: str
    checksum: str
    is_current: bool
    accepted_for_upload: bool
    activated_at: datetime | None
    created_at: datetime
    created_by_name: str | None
    from_release: bool
    new_columns: list[TemplateColumnOut]


class MarketDataSourceOut(OutModel):
    source: str
    last_status: str | None
    last_run_at: datetime | None
    last_ok_at: datetime | None
    last_ok_date: date | None


class MarketDataRunOut(OutModel):
    id: str
    source: str
    for_date: date | None
    started_at: datetime
    finished_at: datetime | None
    status: str
    rows_loaded: int | None
    error: str | None
    started_by_name: str | None


class StaleInstrumentOut(OutModel):
    instrument_id: str
    name: str
    isin: str | None
    asset_class: str
    last_price_date: date | None


class MarketDataStatusOut(OutModel):
    downloads_on: bool
    sources: list[MarketDataSourceOut]
    runs: list[MarketDataRunOut]
    stale: list[StaleInstrumentOut]


class DeletedRecordOut(OutModel):
    entity_type: str
    id: str
    label: str
    client_id: str | None
    client_code: str | None
    client_name: str | None
    client_deleted: bool
    deleted_at: datetime | None
    deleted_by_name: str | None
    deleted_reason: str | None


class AuditEntryOut(OutModel):
    id: int
    event_time: datetime
    event_type: str
    entity_type: str
    entity_id: str | None
    user_id: str | None
    user_name: str | None
    client_id: str | None
    client_code: str | None
    batch_id: str | None
    reason: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip_address: str | None
    user_agent: str | None
    request_id: str | None
    session_id: str | None


class AuditOptionsOut(OutModel):
    event_types: list[str]
    entity_types: list[str]


class ReportOut(OutModel):
    id: str
    client_id: str
    client_name: str
    client_code: str
    report_date: str
    sections: list[str]
    format: Literal["pdf", "xlsx"]
    status: Literal["queued", "generating", "ready", "failed"]
    is_draft: bool
    file_size: int | None
    failure_detail: str | None
    generated_by: str
    requested_at: str
    generated_at: str | None


class ReportLinkOut(OutModel):
    url: str
    filename: str
    expires_at: str


class ReturnOut(OutModel):
    """One period. Returns are percentage points; per year from 1Y over more than a year."""

    period: str
    value: str | None  # before CREST's fee
    net: str | None  # after CREST's fee
    xirr: str | None = None  # money-weighted, before CREST's fee; estimated
    benchmark: str | None
    quality: str
    start: str | None
    end: str | None
    partial: bool
    large_flow: bool
    estimated_flows: bool


class ReturnRowOut(OutModel):
    level: str
    key: str | None
    label: str
    is_advised: bool
    returns: list[ReturnOut]
    currency: str | None = None  # of a holding in another currency
    native_returns: list[ReturnOut] | None = None  # the same holding, in that currency


class HistoryPointOut(OutModel):
    date: str
    value: str
    invested: str | None


class ClientPerformanceOut(OutModel):
    client_id: str
    as_of_date: str
    benchmark_id: str | None
    benchmark_name: str | None
    benchmark_loaded: bool
    updating: bool
    accounts_without_fee_terms: list[str]
    accounts_with_estimated_flows: list[str]
    accounts_waiting_for_holdings: list[str]
    periods: list[str]
    rows: list[ReturnRowOut]
    history: list[HistoryPointOut]


class ProductInvestorOut(OutModel):
    client_id: str
    client_code: str
    client_name: str
    accounts: int
    value: str
    committed: str | None
    subscribed: str | None
    crest_fee_pct: str | None  # only when every account has the same terms
    crest_performance_pct: str | None
    returns: list[ReturnOut]


class ProductPerformanceOut(OutModel):
    product_id: str
    as_of_date: str
    benchmark_id: str | None
    benchmark_name: str | None
    benchmark_loaded: bool
    aum: str
    account_count: int
    returns: list[ReturnOut]
    investors: list[ProductInvestorOut]
    history: list[HistoryPointOut]
    updating: bool


class DashboardClassOut(OutModel):
    key: str
    value: str


class DashboardProductOut(OutModel):
    product_id: str
    name: str
    value: str
    clients: int


class DashboardAccountOut(OutModel):
    client_id: str
    client_code: str
    client_name: str
    account_id: str
    account_code: str
    as_of_date: str | None
    age_days: int | None


class DashboardActionOut(OutModel):
    id: str
    title: str
    due_date: str
    overdue: bool
    client_id: str
    client_name: str


class MoverOut(OutModel):
    instrument_id: str
    name: str
    change_pct: str | None
    effect: str


class TopMoversOut(OutModel):
    up: list[MoverOut]
    down: list[MoverOut]


class DashboardOut(OutModel):
    as_of_date: str
    advised_aum: str
    advised_invested: str | None  # None: some holdings have no cost
    active_clients: int
    by_asset_class: list[DashboardClassOut]
    by_product: list[DashboardProductOut]
    returns: list[ReturnOut]  # empty until the worker has worked them out once
    returns_as_of: str | None
    returns_computed_at: str | None
    accounts_without_fee_terms: int
    accounts_waiting_for_holdings: list[DashboardAccountOut]
    history: list[HistoryPointOut]
    top_movers: TopMoversOut
    benchmark_name: str
    stale_count: int
    stale_accounts: list[DashboardAccountOut]
    actions_due: list[DashboardActionOut]
    uploads_awaiting_review: int | None = None  # Analyst and Admin
    unverified_instruments: int | None = None  # Admin


class ProductNavOut(OutModel):
    nav_date: str
    nav: str
    source: str


class BenchmarkOut(OutModel):
    id: str
    name: str
