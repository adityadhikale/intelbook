"""Advisory content as the template shows it, and the checks that need the database
(PLAN.md §9.5, §11.5 E-250). Shared by the pre-filled download and the upload staging, so a row
read back from a downloaded file compares equal to the row it came from."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.advisory import (
    ActionItem,
    AllocationPlan,
    AllocationPlanLine,
    DataRequest,
    ReconciliationNote,
    ReviewNote,
)
from app.models.holder import Holder
from app.models.product import Product
from app.models.user import User
from app.services.clients import IST
from app.template.reader import Issue, ReadResult

CRORE = Decimal(10_000_000)
# Template sheet -> (model, entity type staged and audited).
BY_ID = {
    "Review Notes": ReviewNote,
    "Action Plan": ActionItem,
    "Data Requests": DataRequest,
    "Notes & Reconciliation": ReconciliationNote,
}


async def held_advisory(db: AsyncSession, client_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    """The client's live advisory rows by sheet, in the template's column keys."""
    accounts = {
        a.id: a.account_code
        for a in (await db.execute(select(Account).where(Account.client_id == client_id))).scalars()
    }
    holders = {
        h.id: h.holder_code
        for h in (await db.execute(select(Holder).where(Holder.client_id == client_id))).scalars()
    }
    products = {p.id: p.name for p in (await db.execute(select(Product))).scalars()}
    users = {u.id: u.full_name for u in (await db.execute(select(User))).scalars()}

    def live(model: Any) -> Any:
        return (
            select(model)
            .where(model.client_id == client_id, model.is_deleted.is_(False))
            .order_by(model.created_at, model.id)
        )

    out: dict[str, list[dict[str, Any]]] = {}
    out["Review Notes"] = [
        {
            "id": str(n.id), "theme": n.theme, "scope": n.scope, "observation": n.observation,
            "suggestion": n.direction, "priority": n.priority, "meeting_date": n.meeting_date,
            "next_review_date": n.next_review_date, "status": n.status,
        }
        for n in (await db.execute(live(ReviewNote))).scalars()
    ]  # fmt: skip
    out["Action Plan"] = [
        {
            "id": str(a.id), "action": a.title, "detail": a.detail,
            "owner": users.get(a.owner_user_id) if a.owner_user_id else a.owner_text,
            "timing": a.timing, "due_date": a.due_date,
            "review_id": str(a.review_note_id) if a.review_note_id else None,
            "priority": a.priority, "status": a.status,
        }
        for a in (await db.execute(live(ActionItem))).scalars()
    ]  # fmt: skip
    out["Data Requests"] = [
        {
            "id": str(r.id), "item": r.item, "requested_on": r.requested_on, "due_date": r.due_date,
            "status": r.status, "resolved_on": r.resolved_on,
        }
        for r in (await db.execute(live(DataRequest))).scalars()
    ]  # fmt: skip
    out["Notes & Reconciliation"] = [
        {
            "id": str(n.id), "topic": n.topic,
            "account_code": accounts.get(n.account_id) if n.account_id else None,
            "related_sheet": n.related_sheet, "discrepancy_type": n.discrepancy_type,
            "note": n.note, "resolution": n.resolution,
            "resolved_on": n.resolved_at.astimezone(IST).date() if n.resolved_at else None,
        }
        for n in (await db.execute(live(ReconciliationNote))).scalars()
    ]  # fmt: skip
    plans = (
        await db.execute(
            live(AllocationPlan).where(AllocationPlan.status != "superseded"),
        )
    ).scalars()
    rows: list[dict[str, Any]] = []
    for plan in plans:
        lines = (
            await db.execute(
                select(AllocationPlanLine)
                .where(
                    AllocationPlanLine.plan_id == plan.id,
                    AllocationPlanLine.is_deleted.is_(False),
                )
                .order_by(AllocationPlanLine.created_at, AllocationPlanLine.id)
            )
        ).scalars()
        for ln in lines:
            rows.append(
                {
                    "plan_name": plan.plan_name, "plan_date": plan.plan_date,
                    "target": products.get(ln.product_id) if ln.product_id else ln.asset_class,
                    "holder_code": holders.get(ln.holder_id) if ln.holder_id else None,
                    "account_code": accounts.get(ln.account_id) if ln.account_id else None,
                    "target_amount_cr": (
                        ln.target_amount_inr / CRORE if ln.target_amount_inr is not None else None
                    ),
                    "target_pct": ln.target_pct, "expected_return_pct": ln.expected_return_pct,
                    "allocation_type": ln.line_type, "deployment_timeline": ln.deployment_timeline,
                    "deploy_by_date": ln.deploy_by_date, "status": ln.status, "notes": ln.notes,
                }
            )  # fmt: skip
    out["Allocation Plan"] = rows
    return out


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value).strip())
    except ValueError:
        return None


async def id_issues(db: AsyncSession, client_id: uuid.UUID, result: ReadResult) -> list[Issue]:
    """E-250: an ID that is not a live record of this client (or is given twice), and a Linked
    Review ID that is not one of its review notes. Such a row is left out of the staging."""
    out: list[Issue] = []
    for sheet, model in BY_ID.items():
        rows = result.sheets.get(sheet, [])
        wanted = {r.values.get("id") for r in rows if r.values.get("id")}
        found = await _live_ids(db, model, client_id, wanted)
        seen: set[uuid.UUID] = set()
        for row in rows:
            raw = row.values.get("id")
            if not raw:
                continue
            key = _uuid(raw)
            if key is None or key not in found:
                out.append(_issue(sheet, row.number, f"ID {raw} is not a record of this client."))
            elif key in seen:
                out.append(_issue(sheet, row.number, f"ID {raw} is on more than one row."))
            else:
                seen.add(key)
    links = {r.values.get("review_id") for r in result.sheets.get("Action Plan", [])} - {None, ""}
    if links:
        reviews = await _live_ids(db, ReviewNote, client_id, links)
        for row in result.sheets.get("Action Plan", []):
            raw = row.values.get("review_id")
            if raw and (_uuid(raw) is None or _uuid(raw) not in reviews):
                out.append(
                    _issue("Action Plan", row.number, f"Review ID {raw} is not a review note of "
                           "this client.", "Linked Review ID")
                )  # fmt: skip
    return out


def _issue(sheet: str, row: int, text: str, column: str | None = None) -> Issue:
    return Issue("E-250", "error", f"{sheet} row {row}: {text}", sheet, row, column)


async def _live_ids(
    db: AsyncSession, model: Any, client_id: uuid.UUID, raw: Sequence[Any] | set[Any]
) -> set[uuid.UUID]:
    ids = [u for u in (_uuid(r) for r in raw) if u is not None]
    if not ids:
        return set()
    rows = await db.execute(
        select(model.id).where(
            model.id.in_(ids), model.client_id == client_id, model.is_deleted.is_(False)
        )
    )
    return set(rows.scalars())
