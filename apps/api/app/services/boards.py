"""The boards of the advisory portal (PLAN.md M7, §15 screens 9 and 16): the action items and
data requests of every client in one list, and who moved a record from one status to another.

The history is read from the audit log, which already holds every change. The reason of a
change is shown to Analysts and Admins only.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.roles import Role, role_allows
from app.models.advisory import ActionItem, AllocationPlan, DataRequest
from app.models.audit import AuditLog
from app.models.client import Client
from app.models.user import User
from app.services.advisory_crud import SPECS, _iso, _now, _today
from app.services.holders import _live_client
from app.template.normalise import name_key

DONE_FOR = timedelta(days=30)  # finished records stay on the board this long
FINISHED = {"action_item": ("done", "dropped"), "data_request": ("received", "closed")}
CHANGES = ("CREATE", "UPDATE", "DELETE", "RESTORE")


def _open_or_recent(model: Any, entity: str, finished: Any, since: Any) -> Any:
    """`finished` is when it was; a dropped action has no such time, so its last change counts."""
    return or_(
        model.status.not_in(FINISHED[entity]),
        finished >= since,
        and_(finished.is_(None), func.coalesce(model.updated_at, model.created_at) >= _recent()),
    )


def _recent() -> datetime:
    return _now() - DONE_FOR


def _client(client: Client) -> dict[str, Any]:
    return {
        "clientId": str(client.id),
        "clientCode": client.client_code,
        "clientName": client.name,
    }


async def firm_actions(db: AsyncSession) -> list[dict[str, Any]]:
    """Open action items of every live client and those finished in the last 30 days, the
    nearest due date first."""
    rows = await db.execute(
        select(ActionItem, Client, User.full_name)
        .join(Client, Client.id == ActionItem.client_id)
        .outerjoin(User, User.id == ActionItem.owner_user_id)
        .where(
            ActionItem.is_deleted.is_(False),
            Client.is_deleted.is_(False),
            _open_or_recent(ActionItem, "action_item", ActionItem.completed_at, _recent()),
        )
        .order_by(ActionItem.due_date.asc().nulls_last(), ActionItem.created_at, ActionItem.id)
    )
    day = _today()
    return [
        {
            "id": str(a.id),
            **_client(client),
            "title": a.title,
            "ownerName": owner or a.owner_text,
            "dueDate": _iso(a.due_date),
            "timing": a.timing,
            "priority": a.priority,
            "status": a.status,
            "overdue": a.due_date is not None
            and a.due_date < day
            and a.status not in FINISHED["action_item"],
        }
        for a, client, owner in rows.tuples()
    ]


async def firm_requests(db: AsyncSession) -> list[dict[str, Any]]:
    """Open data requests of every live client and those finished in the last 30 days."""
    rows = await db.execute(
        select(DataRequest, Client)
        .join(Client, Client.id == DataRequest.client_id)
        .where(
            DataRequest.is_deleted.is_(False),
            Client.is_deleted.is_(False),
            _open_or_recent(
                DataRequest, "data_request", DataRequest.resolved_on, _today() - DONE_FOR
            ),
        )
        .order_by(DataRequest.due_date.asc().nulls_last(), DataRequest.created_at, DataRequest.id)
    )
    day = _today()
    return [
        {
            "id": str(r.id),
            **_client(client),
            "item": r.item,
            "requestedOn": _iso(r.requested_on),
            "dueDate": _iso(r.due_date),
            "resolvedOn": _iso(r.resolved_on),
            "status": r.status,
            "overdue": r.due_date is not None
            and r.due_date < day
            and r.status not in FINISHED["data_request"],
        }
        for r, client in rows.tuples()
    ]


async def _events(
    db: AsyncSession, entity: str, ids: Collection[uuid.UUID], role: Role
) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(AuditLog, User.full_name)
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(
            AuditLog.entity_type == entity,
            AuditLog.entity_id.in_(ids),
            AuditLog.event_type.in_(CHANGES),
        )
        .order_by(AuditLog.id.desc())
    )
    reasons = role_allows(role, Role.ANALYST)
    out: list[dict[str, Any]] = []
    for event, name in rows.tuples():
        before, after = event.before_state or {}, event.after_state or {}
        old, new = before.get("status"), after.get("status")
        lines = after.get("lineStatus") or []
        if event.event_type == "UPDATE" and old == new and not lines:
            continue  # something else changed
        out.append(
            {
                "at": event.event_time.isoformat(),
                "byName": name,
                "event": event.event_type.lower(),
                "fromStatus": old if event.event_type == "UPDATE" and old != new else None,
                "toStatus": new if old != new else None,
                "version": after.get("version") if isinstance(after.get("version"), int) else None,
                "planDate": after.get("plan_date"),
                "lines": lines,
                "fromUpload": event.batch_id is not None,
                "reason": event.reason if reasons else None,
            }
        )
    return out


async def status_history(
    db: AsyncSession, client_id: uuid.UUID, entity: str, item_id: uuid.UUID, role: Role
) -> list[dict[str, Any]]:
    """Newest first: when the record was added, each change of status, archiving and restoring."""
    await _live_client(db, client_id)
    obj = await db.get(SPECS[entity].model, item_id)
    if obj is None or obj.is_deleted or obj.client_id != client_id:
        raise AppError(404, "Not found.")
    return await _events(db, entity, [item_id], role)


async def plan_history(
    db: AsyncSession, client_id: uuid.UUID, plan_id: uuid.UUID, role: Role
) -> list[dict[str, Any]]:
    """The same for a plan: over every version and date of its name, with its lines' statuses."""
    await _live_client(db, client_id)
    plans = list(
        (
            await db.execute(select(AllocationPlan).where(AllocationPlan.client_id == client_id))
        ).scalars()
    )
    plan = next((p for p in plans if p.id == plan_id and not p.is_deleted), None)
    if plan is None:
        raise AppError(404, "Plan not found.")
    same = [p.id for p in plans if name_key(p.plan_name) == name_key(plan.plan_name)]
    return await _events(db, "allocation_plan", same, role)
