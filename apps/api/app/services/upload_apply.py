"""Applying the sheets that are not holdings when an upload is committed (PLAN.md §9.6, §10.7).

Client, Holders, Accounts and Products & Fees come first (`apply_structure`): a holdings batch
for a new account needs the account to exist. PMS Summary, Cash Flows, the advisory sheets
(review notes, actions, data requests, reconciliation notes, allocation plans) and the missing
items the user ticked come after the snapshots (`apply_records`). Everything runs in the
commit's own transaction: the create and update services are called with `commit=False`,
so they validate and audit exactly as a portal edit does, and any refusal rolls the whole
commit back.

Each staged change names its sheet and row. The values come from the stored file, not from the
staging table (which holds a PAN only as its last four digits). A blank cell changes nothing.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.roles import Role
from app.core.security.pan import PanGuard
from app.models.account import Account
from app.models.advisory import (
    ActionItem,
    AllocationPlan,
    AllocationPlanLine,
    DataRequest,
    ReconciliationNote,
    ReviewNote,
)
from app.models.client import Client
from app.models.holder import Holder
from app.models.holdings import CashFlow, PmsStatementSummary
from app.models.product import ClientInvestment, FeeSchedule, Product
from app.models.upload import Upload, UploadChange
from app.models.user import User
from app.services import accounts as accounts_service
from app.services import clients as clients_service
from app.services import holders as holders_service
from app.services import investments as investments_service
from app.services.allocation_plans import (
    _live_lines,
    keep_newest,
    line_status_changes,
    newer_active,
    same_lines,
)
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import IST
from app.services.products import by_key
from app.template.holdingline import CommitError
from app.template.normalise import name_key
from app.template.reader import Row
from app.template.sheetdiff import PLAN_SHEET, plan_groups
from app.template.validate import MANAGER_FEES, product_key

MASKED = re.compile(r"^X{6}[A-Z0-9]{4}$", re.IGNORECASE)
CLIENT_FIELDS = ("name", "client_type", "status", "onboarding_date", "risk_profile", "notes")
HOLDER_FIELDS = ("name", "holder_type", "relation", "date_of_birth", "tax_status", "notes")
ACCOUNT_FIELDS = (
    "label", "account_type", "provider", "external_ref", "depository", "currency", "is_advised",
    "sleeve", "status", "opened_on", "closed_on", "notes",
)  # fmt: skip
PMS_FIELDS = (
    "equity_cost", "equity_value", "cash_balance", "payables", "total_value",
    "realised_gain_reported", "income_reported", "return_reported", "return_period_text",
    "source_text",
)  # fmt: skip
EXTERNAL_FLOWS = ("deposit", "withdrawal")
CRORE = Decimal(10_000_000)
RETURN_LIMIT = Decimal(1000)  # the column holds three digits before the point


@dataclass
class Applier:
    db: AsyncSession
    ctx: RequestInfo
    auth: AuthContext
    pans: PanGuard
    upload: Upload
    client: Client
    rows: dict[tuple[str, int], Row]
    changes: list[UploadChange]
    now: datetime
    # Audit rows written together at the end of the commit (write_audits), so after the rows
    # of the client, holders, accounts, advisory items and client views, written as they go.
    trail: list[AuditEvent] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    holders: dict[str, Holder] = field(default_factory=dict)
    accounts: dict[str, Account] = field(default_factory=dict)
    products: dict[str, Product] = field(default_factory=dict)

    # --- lookups -------------------------------------------------------------------------

    def count(self, what: str) -> None:
        self.counts[what] = self.counts.get(what, 0) + 1

    def row(self, change: UploadChange) -> Row:
        found = self.rows.get((change.sheet_name, change.row_number or 0))
        if found is None:
            raise CommitError(f"{change.sheet_name} row {change.row_number} is not in the file.")
        return found

    def where(self, change: UploadChange) -> str:
        return f"{change.sheet_name} row {change.row_number}"

    async def load(self) -> None:
        client_id = self.client.id
        for holder in (
            await self.db.execute(
                select(Holder).where(Holder.client_id == client_id, Holder.is_deleted.is_(False))
            )
        ).scalars():
            self.holders[holder.holder_code.upper()] = holder
        for account in (
            await self.db.execute(
                select(Account).where(Account.client_id == client_id, Account.is_deleted.is_(False))
            )
        ).scalars():
            self.accounts[account.account_code.upper()] = account
        self.products = await by_key(self.db)

    def holder(self, code: Any, where: str) -> Holder:
        found = self.holders.get(str(code or "").strip().upper())
        if found is None:
            raise CommitError(f"{where}: Holder Code {code} is not in this client.")
        return found

    def account(self, code: Any, where: str) -> Account:
        found = self.accounts.get(str(code or "").strip().upper())
        if found is None:
            raise CommitError(f"{where}: Account Code {code} is not in this client.")
        return found

    def product(self, name: Any, where: str) -> Product:
        found = self.products.get(product_key(name))
        if found is None:
            raise CommitError(f"{where}: the product {name} is not in IntelBook.")
        return found

    def event(
        self, kind: str, entity: str, entity_id: uuid.UUID, after: dict[str, Any],
        before: dict[str, Any] | None = None,
    ) -> AuditEvent:  # fmt: skip
        return AuditEvent(
            event_type=kind,
            entity_type=entity,
            entity_id=entity_id,
            client_id=self.client.id,
            batch_id=self.upload.id,
            user_id=self.auth.user.id,
            session_id=self.auth.session.id,
            before_state=before,
            after_state=after,
            ip_address=self.ctx.ip_address,
            user_agent=self.ctx.user_agent,
            request_id=self.ctx.request_id,
        )

    def today(self) -> date:
        return self.now.astimezone(IST).date()

    def archiving_reviews(self) -> set[uuid.UUID]:
        out: set[uuid.UUID] = set()
        for change in self.ticked("review_note"):
            try:
                out.add(uuid.UUID(str((change.old_values or {}).get("id"))))
            except ValueError:
                continue
        return out

    def staged(self, entity: str, *kinds: str) -> list[UploadChange]:
        return [c for c in self.changes if c.entity_type == entity and c.change_type in kinds]

    def ticked(self, entity: str) -> list[UploadChange]:
        return [
            c
            for c in self.changes
            if c.entity_type == entity and c.change_type == "missing" and c.apply_missing
        ]


def _given(row: Row, keys: tuple[str, ...], changed: set[str] | None) -> dict[str, Any]:
    """The cells to write: a blank cell never does, and an update writes only what differs."""
    return {
        k: row.values[k]
        for k in keys
        if row.values.get(k) is not None and (changed is None or k in changed)
    }


def _plain(change: UploadChange) -> set[str]:
    return set(change.changed_fields or ())


# --- Client -----------------------------------------------------------------------------------


async def _client(a: Applier) -> None:
    for change in a.staged("client", "added", "updated"):
        if change.change_type == "added":
            raise CommitError("The Client sheet names a different client from this upload.")
        row, changed = a.row(change), _plain(change)
        values = _given(row, CLIENT_FIELDS, changed)
        if "relationship_manager" in changed and row.values.get("relationship_manager"):
            name = str(row.values["relationship_manager"]).strip()
            managers = list(
                (
                    await a.db.execute(
                        select(User).where(User.full_name == name, User.is_active.is_(True))
                    )
                ).scalars()
            )
            if len(managers) != 1:
                raise CommitError(
                    f"{a.where(change)}: {name} is not exactly one active IntelBook user."
                )
            values["relationship_manager_id"] = managers[0].id
        if values:
            await clients_service.update_client(
                a.db, a.ctx, a.auth, a.client.id, values, expected_version=None, commit=False
            )
            a.count("client_updated")


# --- Holders ----------------------------------------------------------------------------------


def _real_pan(value: Any, where: str) -> str:
    text = str(value).strip()
    if MASKED.match(text):
        raise CommitError(
            f"{where}: the PAN is shown masked. Enter the full PAN, or leave the cell as "
            "downloaded to keep the stored one."
        )
    return text


async def _holders(a: Applier) -> None:
    for change in a.staged("holder", "added", "updated"):
        row, where = a.row(change), a.where(change)
        if change.change_type == "added":
            pan = row.values.get("pan")
            saved = await holders_service.create_holder(
                a.db, a.ctx, a.auth, a.pans, a.client.id,
                holder_code=str(row.values["holder_code"]),
                name=str(row.values.get("name") or ""),
                holder_type=str(row.values.get("holder_type") or ""),
                relation=row.values.get("relation"),
                pan=_real_pan(pan, where) if pan else None,
                date_of_birth=row.values.get("date_of_birth"),
                tax_status=row.values.get("tax_status"),
                kyc_status=None,
                notes=row.values.get("notes"),
                commit=False,
            )  # fmt: skip
            a.holders[saved.row.holder.holder_code.upper()] = saved.row.holder
            a.count("holders_added")
            continue
        holder = a.holder(row.values.get("holder_code"), where)
        changed = _plain(change)
        values = _given(row, HOLDER_FIELDS, changed)
        if "pan" in changed and row.values.get("pan"):
            values["pan"] = _real_pan(row.values["pan"], where)
        if values:
            await holders_service.update_holder(
                a.db, a.ctx, a.auth, a.pans, holder.id, values, expected_version=None,
                commit=False,
            )  # fmt: skip
            a.count("holders_updated")


# --- Accounts ---------------------------------------------------------------------------------


async def _accounts(a: Applier) -> None:
    for change in a.staged("account", "added", "updated"):
        row, where = a.row(change), a.where(change)
        holder_code = row.values.get("holder_code")
        if change.change_type == "added":
            product_name = row.values.get("product")
            product = a.product(product_name, where) if product_name else None
            advised = row.values.get("is_advised")
            saved = await accounts_service.create_account(
                a.db, a.ctx, a.auth, a.client.id,
                account_code=str(row.values["account_code"]),
                holder_id=a.holder(holder_code, where).id,
                product_id=product.id if product else None,
                label=row.values.get("label"),
                account_type=str(row.values.get("account_type") or ""),
                provider=str(row.values.get("provider") or ""),
                external_ref=row.values.get("external_ref"),
                depository=row.values.get("depository"),
                dp_id=None,
                currency=str(row.values.get("currency") or "INR"),
                is_advised=bool(advised) if isinstance(advised, bool) else False,
                sleeve=row.values.get("sleeve"),
                status=str(row.values.get("status") or "active"),
                opened_on=row.values.get("opened_on"),
                closed_on=row.values.get("closed_on"),
                notes=row.values.get("notes"),
                commit=False,
            )  # fmt: skip
            a.accounts[saved.account.account_code.upper()] = saved.account
            a.count("accounts_added")
            continue
        account = a.account(row.values.get("account_code"), where)
        changed = _plain(change)
        values = _given(row, ACCOUNT_FIELDS, changed)
        if "holder_code" in changed and holder_code:
            values["holder_id"] = a.holder(holder_code, where).id
        if "product" in changed and row.values.get("product"):
            values["product_id"] = a.product(row.values["product"], where).id
        if values:
            await accounts_service.update_account(
                a.db, a.ctx, a.auth, account.id, values, expected_version=None, commit=False
            )
            a.count("accounts_updated")


# --- Products & Fees --------------------------------------------------------------------------


async def _open_terms(a: Applier, investment_id: uuid.UUID, party: str) -> FeeSchedule | None:
    return (
        await a.db.execute(
            select(FeeSchedule).where(
                FeeSchedule.scope == "client_investment",
                FeeSchedule.scope_id == investment_id,
                FeeSchedule.fee_party == party,
                FeeSchedule.effective_to.is_(None),
                FeeSchedule.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def _fees(
    a: Applier, account: Account, investment: ClientInvestment, row: Row, changed: set[str] | None
) -> None:
    """New effective-dated fee terms when the file's differ from the open ones. A blank cell
    keeps the current term. Terms from an Analyst wait for an Admin's approval."""
    where = f"Products & Fees: {account.account_code}"
    effective = row.values.get("effective_from") or investment.start_date
    approved = a.auth.role == Role.ADMIN
    wanted = {k: row.values[k] for k in MANAGER_FEES if row.values.get(k) is not None}
    hwm = row.values.get("high_water_mark")
    if (changed is None and (wanted or hwm is not None)) or (
        changed is not None and (changed & {*MANAGER_FEES, "high_water_mark"})
    ):
        current = await _open_terms(a, investment.id, "product_manager")
        terms = {k: getattr(current, k) if current else None for k in MANAGER_FEES} | wanted
        keep_hwm = hwm if isinstance(hwm, bool) else bool(current and current.high_water_mark)
        if any(v is not None for v in terms.values()):
            await investments_service.add_investment_fees(
                a.db, a.ctx, a.auth, account.id,
                investment_id=investment.id,
                approved=approved,
                fee_party="product_manager",
                **terms,
                high_water_mark=keep_hwm,
                catch_up=bool(current and current.catch_up),
                crystallisation=current.crystallisation if current else None,
                effective_from=effective,
                notes=row.values.get("notes"),
                commit=False,
            )  # fmt: skip
            a.count("fee_terms_added")
        elif wanted or hwm is not None:
            raise CommitError(f"{where}: enter at least one fee percentage.")
    crest = row.values.get("crest_fee_pct")
    if crest is not None and (changed is None or "crest_fee_pct" in changed):
        await investments_service.add_investment_fees(
            a.db, a.ctx, a.auth, account.id,
            investment_id=investment.id,
            approved=approved,
            fee_party="crest",
            operation_fee_pct=None,
            management_fee_pct=crest,
            performance_fee_pct=None,
            hurdle_pct=None,
            high_water_mark=False,
            catch_up=False,
            crystallisation=None,
            effective_from=effective,
            notes=None,
            commit=False,
        )  # fmt: skip
        a.count("fee_terms_added")


def _status(end: date | None, today: date) -> str:
    return "redeemed" if end is not None and end <= today else "active"


async def _investment(
    a: Applier, account_id: uuid.UUID, product_id: uuid.UUID, start: date
) -> ClientInvestment | None:
    return (
        await a.db.execute(
            select(ClientInvestment).where(
                ClientInvestment.account_id == account_id,
                ClientInvestment.product_id == product_id,
                ClientInvestment.start_date == start,
                ClientInvestment.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def _products(a: Applier) -> None:
    for change in a.staged("client_investment", "added", "updated"):
        row, where = a.row(change), a.where(change)
        account = a.account(row.values.get("account_code"), where)
        product = a.product(row.values.get("product"), where)
        start = row.values.get("start_date")
        if not isinstance(start, date):
            raise CommitError(f"{where}: Start Date is missing.")
        existing = await _investment(a, account.id, product.id, start)
        if change.change_type == "added":
            if existing is not None:
                raise CommitError(f"{where}: this investment now exists. Re-run the checks.")
            end = row.values.get("end_date")
            made = await investments_service.create_investment(
                a.db, a.ctx, a.auth, account.id,
                product_id=product.id,
                start_date=start,
                end_date=end,
                committed_amount=row.values.get("committed_amount"),
                subscribed_amount=row.values.get("subscribed_amount"),
                currency=account.currency,
                status=_status(end, a.today()),
                commit=False,
            )  # fmt: skip
            await _fees(a, account, made.investment, row, None)
            a.count("investments_added")
            continue
        if existing is None:
            raise CommitError(f"{where}: this investment is no longer in IntelBook.")
        changed = _plain(change)
        values = _given(row, ("end_date", "committed_amount", "subscribed_amount"), changed)
        if "end_date" in values:
            values["status"] = _status(values["end_date"], a.today())
        if values:
            await investments_service.update_investment(
                a.db, a.ctx, a.auth, existing.id, values, expected_version=None, commit=False
            )
        await _fees(a, account, existing, row, changed)
        a.count("investments_updated")


async def apply_structure(a: Applier) -> dict[str, Account]:
    """Client, holders, accounts and products & fees. Returns the client's accounts by code."""
    await a.load()
    await _client(a)
    await _holders(a)
    await _accounts(a)
    await _products(a)
    await a.db.flush()
    return a.accounts


# --- PMS Summary, Cash Flows, missing items ---------------------------------------------------


def _check_return(value: Decimal | None, where: str) -> None:
    if value is not None and abs(value) >= RETURN_LIMIT:
        raise CommitError(f"{where}: Reported Return % is too large to store.")


async def _pms(a: Applier) -> None:
    for change in a.staged("pms_summary", "added", "updated"):
        row, where = a.row(change), a.where(change)
        account = a.account(row.values.get("account_code"), where)
        day = row.values.get("as_of_date")
        if not isinstance(day, date):
            raise CommitError(f"{where}: As-of Date is missing.")
        _check_return(row.values.get("return_reported"), where)
        product = row.values.get("product")
        product_id = a.product(product, where).id if product else None
        found = (
            await a.db.execute(
                select(PmsStatementSummary).where(
                    PmsStatementSummary.account_id == account.id,
                    PmsStatementSummary.as_of_date == day,
                    PmsStatementSummary.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if change.change_type == "added":
            if found is not None:
                raise CommitError(f"{where}: a summary for this date now exists. Re-run.")
            if row.values.get("total_value") is None:
                raise CommitError(f"{where}: Total Portfolio Value is missing.")
            made = PmsStatementSummary(
                id=uuid.uuid4(), account_id=account.id, as_of_date=day, product_id=product_id,
                upload_id=a.upload.id, created_by=a.auth.user.id,
                **{k: row.values.get(k) for k in PMS_FIELDS},
            )  # fmt: skip
            a.db.add(made)
            a.trail.append(a.event("CREATE", "pms_summary", made.id, _pms_view(made)))
            a.count("pms_added")
            continue
        if found is None:
            raise CommitError(f"{where}: this summary is no longer in IntelBook.")
        values = _given(row, PMS_FIELDS, _plain(change))
        if "product" in _plain(change) and product_id is not None:
            values["product_id"] = product_id
        for key, value in values.items():
            setattr(found, key, value)
        found.updated_at, found.updated_by, found.upload_id = a.now, a.auth.user.id, a.upload.id
        a.trail.append(a.event("UPDATE", "pms_summary", found.id, _pms_view(found)))
        a.count("pms_updated")


def _pms_view(p: PmsStatementSummary) -> dict[str, Any]:
    out: dict[str, Any] = {"as_of_date": p.as_of_date.isoformat()}
    for key in PMS_FIELDS:
        value = getattr(p, key)
        if value is not None:
            out[key] = format(value, "f") if isinstance(value, Decimal) else value
    return out


def _amount_inr(amount: Decimal, currency: str, fx: Decimal | None) -> Decimal | None:
    if currency == "INR":
        return amount
    return amount * fx if fx is not None else None


async def _cash(a: Applier) -> None:
    for change in a.staged("cash_flow", "added", "updated"):
        row, where = a.row(change), a.where(change)
        account = a.account(row.values.get("account_code"), where)
        day = row.values.get("date")
        kind = str(row.values.get("flow_type") or "")
        amount = row.values.get("amount")
        currency = str(row.values.get("currency") or "INR").upper()
        if not isinstance(day, date) or not isinstance(amount, Decimal):
            raise CommitError(f"{where}: Date and Amount are needed.")
        fx = row.values.get("fx_rate")
        if currency != "INR" and fx is None:
            raise CommitError(f"{where}: FX Rate to INR is needed for {currency}.")
        if change.change_type == "added":
            made = CashFlow(
                id=uuid.uuid4(), account_id=account.id, flow_date=day, flow_type=kind,
                amount=amount, currency=currency, fx_rate=fx,
                amount_inr=_amount_inr(amount, currency, fx),
                is_external=kind in EXTERNAL_FLOWS, source="template", upload_id=a.upload.id,
                notes=row.values.get("notes"), created_by=a.auth.user.id,
            )  # fmt: skip
            a.db.add(made)
            a.trail.append(a.event("CREATE", "cash_flow", made.id, _flow_view(made)))
            a.count("cash_flows_added")
            continue
        found = await _nth_flow(a, change, account.id, day, kind, amount, currency)
        values = _given(row, ("fx_rate", "notes"), _plain(change))
        for key, value in values.items():
            setattr(found, key, value)
        found.amount_inr = _amount_inr(found.amount, found.currency, found.fx_rate)
        found.updated_at, found.updated_by = a.now, a.auth.user.id
        a.trail.append(a.event("UPDATE", "cash_flow", found.id, _flow_view(found)))
        a.count("cash_flows_updated")


async def _nth_flow(
    a: Applier, change: UploadChange, account_id: uuid.UUID, day: date, kind: str,
    amount: Decimal, currency: str,
) -> CashFlow:  # fmt: skip
    """Equal flows on one day are told apart by the order they were stored in; the staged key
    ends in #n for the nth of them."""
    n = int(m.group(1)) if (m := re.search(r"#(\d+)$", change.natural_key or "")) else 1
    found = list(
        (
            await a.db.execute(
                select(CashFlow)
                .where(
                    CashFlow.account_id == account_id,
                    CashFlow.flow_date == day,
                    CashFlow.flow_type == kind,
                    CashFlow.amount == amount,
                    CashFlow.currency == currency,
                    CashFlow.is_deleted.is_(False),
                )
                .order_by(CashFlow.created_at, CashFlow.id)
            )
        ).scalars()
    )
    if len(found) < n:
        raise CommitError(f"{a.where(change)}: this cash flow is no longer in IntelBook.")
    return found[n - 1]


def _flow_view(c: CashFlow) -> dict[str, Any]:
    return {
        "date": c.flow_date.isoformat(), "flow_type": c.flow_type, "amount": format(c.amount, "f"),
        "currency": c.currency, "fx_rate": format(c.fx_rate, "f") if c.fx_rate else None,
    }  # fmt: skip


def _old(change: UploadChange, key: str) -> Any:
    return (change.old_values or {}).get(key)


async def _missing(a: Applier) -> None:
    """The items the user ticked: an account is closed (today), an investment ended (today), a
    holder soft-deleted with a reason (only one with no accounts at all: the commit's blockers
    say so first). Nothing is removed for good."""
    reason = f"Not in upload {a.upload.original_filename or 'the file'}"[:500]
    for change in a.ticked("account"):
        account = a.account(_old(change, "account_code"), "Missing account")
        if account.status != "closed":
            await accounts_service.update_account(
                a.db, a.ctx, a.auth, account.id,
                {"status": "closed", "closed_on": a.today()},
                expected_version=None, commit=False,
            )  # fmt: skip
            a.count("accounts_closed")
    for change in a.ticked("client_investment"):
        account = a.account(_old(change, "account_code"), "Missing investment")
        product = a.product(_old(change, "product"), "Missing investment")
        start = date.fromisoformat(str(_old(change, "start_date")))
        found = await _investment(a, account.id, product.id, start)
        if found is not None and found.end_date is None:
            await investments_service.update_investment(
                a.db, a.ctx, a.auth, found.id,
                {"end_date": a.today(), "status": _status(a.today(), a.today())},
                expected_version=None, commit=False,
            )  # fmt: skip
            a.count("investments_ended")
    for change in a.ticked("holder"):
        holder = a.holder(_old(change, "holder_code"), "Missing holder")
        await holders_service.delete_holder(
            a.db, a.ctx, a.auth, holder.id, reason=reason, expected_version=None, commit=False
        )
        a.count("holders_removed")


# --- Advisory sheets --------------------------------------------------------------------------

# file column -> table column, per sheet
REVIEW_FIELDS = {
    "theme": "theme", "scope": "scope", "observation": "observation", "suggestion": "direction",
    "priority": "priority", "meeting_date": "meeting_date",
    "next_review_date": "next_review_date", "status": "status",
}  # fmt: skip
ACTION_FIELDS = {
    "action": "title", "detail": "detail", "timing": "timing", "due_date": "due_date",
    "priority": "priority", "status": "status",
}  # fmt: skip
REQUEST_FIELDS = {
    "item": "item", "requested_on": "requested_on", "due_date": "due_date", "status": "status",
    "resolved_on": "resolved_on",
}  # fmt: skip
RECON_FIELDS = {
    "topic": "topic", "related_sheet": "related_sheet", "discrepancy_type": "discrepancy_type",
    "note": "note", "resolution": "resolution",
}  # fmt: skip
SHORT = 80  # characters of a name kept in an audit row; the text itself stays in the table


def _uuid(value: Any, where: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value).strip())
    except ValueError:
        raise CommitError(f"{where}: {value} is not a record ID.") from None


async def _by_id(a: Applier, entity: str, model: Any, fields: dict[str, str], label: str) -> None:
    for change in a.staged(entity, "added", "updated"):
        row, where = a.row(change), a.where(change)
        added = change.change_type == "added"
        changed = None if added else _plain(change)
        values: dict[str, Any] = {
            column: row.values[key]
            for key, column in fields.items()
            if row.values.get(key) is not None and (changed is None or key in changed)
        }
        await _extras(a, entity, row, changed, values, where)
        if added:
            obj = model(
                id=uuid.uuid4(), client_id=a.client.id, upload_id=a.upload.id,
                created_by=a.auth.user.id, **values,
            )  # fmt: skip
            a.db.add(obj)
            was = None
        else:
            obj = await a.db.get(model, _uuid(row.values.get("id"), where))
            if obj is None or obj.is_deleted or obj.client_id != a.client.id:
                raise CommitError(f"{where}: this record is no longer in IntelBook.")
            if not values:
                continue
            was = getattr(obj, "status", None)
            for key, value in values.items():
                setattr(obj, key, value)
            obj.updated_at, obj.updated_by, obj.upload_id = a.now, a.auth.user.id, a.upload.id
        await a.db.flush()
        after: dict[str, Any] = {
            label: str(row.values.get(label) or "")[:SHORT], "changed": sorted(values),
        }  # fmt: skip
        before: dict[str, Any] | None = None
        if added and "status" in fields.values():
            await a.db.refresh(obj)  # the status the database gave it, when the cell was blank
            after["status"] = obj.status
        elif "status" in values and values["status"] != was:
            before, after["status"] = {"status": was}, values["status"]
        await write_audit(
            a.db, a.event("CREATE" if added else "UPDATE", entity, obj.id, after, before)
        )
        a.count(f"{entity}_{'added' if added else 'updated'}")


async def _extras(
    a: Applier,
    entity: str,
    row: Row,
    changed: set[str] | None,
    values: dict[str, Any],
    where: str,
) -> None:
    """The columns that are not a plain copy: an owner, a linked note, an account, a date."""

    def sent(key: str) -> bool:
        return row.values.get(key) is not None and (changed is None or key in changed)

    if entity == "action_item":
        if sent("owner"):
            text = str(row.values["owner"]).strip()
            users = list(
                (
                    await a.db.execute(
                        select(User).where(User.full_name == text, User.is_active.is_(True))
                    )
                ).scalars()
            )
            one = users[0] if len(users) == 1 else None
            values["owner_user_id"], values["owner_text"] = (
                (one.id, None) if one is not None else (None, text)
            )  # fmt: skip
        if sent("review_id"):
            link = _uuid(row.values["review_id"], where)
            note = await a.db.get(ReviewNote, link)
            if note is None or note.is_deleted or note.client_id != a.client.id:
                raise CommitError(f"{where}: Review ID {link} is not a review note of this client.")
            if link in a.archiving_reviews():
                raise CommitError(f"{where}: Review ID {link} is being archived in this upload.")
            values["review_note_id"] = link
        if "status" in values:
            values["completed_at"] = a.now if values["status"] == "done" else None
    elif entity == "reconciliation_note":
        if sent("account_code"):
            values["account_id"] = a.account(row.values["account_code"], where).id
        if sent("resolved_on"):
            day = row.values["resolved_on"]
            values["resolved_at"] = datetime(day.year, day.month, day.day, tzinfo=IST)


async def _plans(a: Applier) -> None:
    sheet_rows = sorted(
        (r for (name, _), r in a.rows.items() if name == PLAN_SHEET), key=lambda r: r.number
    )
    groups = plan_groups(sheet_rows)
    for change in a.staged("allocation_plan", "added", "updated"):
        lines = groups.get(change.natural_key or "")
        where = a.where(change)
        if not lines:
            raise CommitError(f"{where}: the plan is not in the file.")
        first = lines[0].values
        name, day = " ".join(str(first["plan_name"]).split()), first["plan_date"]
        same_day = (
            await a.db.execute(
                select(AllocationPlan).where(
                    AllocationPlan.client_id == a.client.id,
                    AllocationPlan.plan_date == day,
                )
            )
        ).scalars()
        # Archived versions too: a version number is never used twice.
        numbered = [p for p in same_day if name_key(p.plan_name) == name_key(name)]
        versions = [p for p in numbered if not p.is_deleted]
        previous = next((v for v in versions if v.status != "superseded"), None)
        old_lines = await _live_lines(a.db, previous.id) if previous is not None else []
        newer = await newer_active(a.db, a.client.id, name, day)
        if previous is None and versions and newer:
            # An older plan already kept as history: a file that still has it adds nothing.
            last = max(versions, key=lambda v: v.version_num)
            asked = [_plan_line(a, last, x, f"{PLAN_SHEET} row {x.number}") for x in lines]
            if same_lines(await _live_lines(a.db, last.id), asked):
                continue
        # A draft older than the active plan stays a draft: made active it would go straight to
        # history, and nothing of that date would be left to edit.
        status = "draft" if newer and previous and previous.status == "draft" else "active"
        for old in versions:
            if old.status != "superseded":
                old.status, old.updated_at, old.updated_by = "superseded", a.now, a.auth.user.id
        await a.db.flush()  # one live version per plan name and date
        plan = AllocationPlan(
            id=uuid.uuid4(), client_id=a.client.id, plan_name=name, plan_date=day,
            version_num=max((v.version_num for v in numbered), default=0) + 1,
            status=status, upload_id=a.upload.id, created_by=a.auth.user.id,
            notes=previous.notes if status == "draft" and previous else None,
        )  # fmt: skip
        a.db.add(plan)
        await a.db.flush()
        made = [_plan_line(a, plan, x, f"{PLAN_SHEET} row {x.number}") for x in lines]
        for i, new in enumerate(made):
            new.created_at = a.now + timedelta(microseconds=i)  # lists in the file's order
            a.db.add(new)
        await a.db.flush()
        after: dict[str, Any] = {
            "plan": name, "plan_date": day.isoformat(), "version": plan.version_num,
            "status": status, "lines": len(lines),
            "supersedes": str(previous.id) if previous is not None else None,
        }  # fmt: skip
        if moved := await line_status_changes(a.db, old_lines, made):
            after["lineStatus"] = moved
        await write_audit(a.db, a.event("CREATE", "allocation_plan", plan.id, after))
        # One active plan per name: the newest date, whichever order the file has them in.
        for old, was, is_now in await keep_newest(a.db, a.client.id, name, a.auth.user.id, a.now):
            await write_audit(a.db, a.event("UPDATE", "allocation_plan", old.id, is_now, was))
        a.count("plans_added" if previous is None else "plans_versioned")


def _plan_line(a: Applier, plan: AllocationPlan, row: Row, where: str) -> AllocationPlanLine:
    v = row.values
    target = str(v.get("target") or "").strip()
    product = a.products.get(product_key(target))
    cr = v.get("target_amount_cr")
    for label, value, limit in (
        ("Target %", v.get("target_pct"), Decimal(1000)),
        ("Expected Return %", v.get("expected_return_pct"), Decimal(1000)),
        ("Target Amount", cr, Decimal(10) ** 8),
    ):
        if value is not None and not (Decimal(0) <= value < limit):
            raise CommitError(f"{where}: {label} is out of range.")
    if not target or (cr is None and v.get("target_pct") is None):
        raise CommitError(f"{where}: give a target, and a Target Amount or a Target %.")
    return AllocationPlanLine(
        id=uuid.uuid4(),
        plan_id=plan.id,
        product_id=product.id if product else None,
        asset_class=None if product else target.lower(),
        holder_id=a.holder(v["holder_code"], where).id if v.get("holder_code") else None,
        account_id=a.account(v["account_code"], where).id if v.get("account_code") else None,
        target_amount_inr=cr * CRORE if cr is not None else None,
        target_pct=v.get("target_pct"),
        expected_return_pct=v.get("expected_return_pct"),
        line_type=v.get("allocation_type"),
        deployment_timeline=v.get("deployment_timeline"),
        deploy_by_date=v.get("deploy_by_date"),
        status=v.get("status") or "planned",
        notes=v.get("notes"),
        created_by=a.auth.user.id,
    )


async def _advisory(a: Applier) -> None:
    await _by_id(a, "review_note", ReviewNote, REVIEW_FIELDS, "theme")
    await _by_id(a, "action_item", ActionItem, ACTION_FIELDS, "action")
    await _by_id(a, "data_request", DataRequest, REQUEST_FIELDS, "item")
    await _by_id(a, "reconciliation_note", ReconciliationNote, RECON_FIELDS, "topic")
    await _plans(a)


async def _archive(a: Applier) -> None:
    """The ticked advisory items are archived: soft-deleted with a reason, and audited. Actions
    go before the review notes they may link to."""
    reason = f"Not in upload {a.upload.original_filename or 'the file'}"[:500]
    order: list[tuple[str, Any]] = [
        ("action_item", ActionItem), ("review_note", ReviewNote),
        ("data_request", DataRequest), ("reconciliation_note", ReconciliationNote),
    ]  # fmt: skip
    for entity, model in order:
        for change in a.ticked(entity):
            where = "Missing " + entity.replace("_", " ")
            obj = await a.db.get(model, _uuid(_old(change, "id"), where))
            if obj is None or obj.is_deleted or obj.client_id != a.client.id:
                continue  # already gone since the review
            obj.is_deleted, obj.deleted_at = True, a.now
            obj.deleted_by, obj.deleted_reason = a.auth.user.id, reason
            if entity == "review_note":  # no live action keeps pointing at an archived note
                for action in (
                    await a.db.execute(
                        select(ActionItem).where(
                            ActionItem.review_note_id == obj.id, ActionItem.is_deleted.is_(False)
                        )
                    )
                ).scalars():
                    action.review_note_id = None
                    action.updated_at, action.updated_by = a.now, a.auth.user.id
            await a.db.flush()
            label = str(_old(change, "_record"))[:SHORT]
            await write_audit(a.db, a.event("DELETE", entity, obj.id, {"label": label}))
            a.count(f"{entity}_archived")


async def apply_records(a: Applier) -> dict[str, int]:
    await _pms(a)
    await _cash(a)
    await _advisory(a)
    await _archive(a)
    await _missing(a)
    return a.counts
