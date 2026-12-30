"""Advisory content edited in the portal: review notes, action items, data requests and
reconciliation notes (PLAN.md §17, §18.8). Analysts and Admins write; every change is audited
in the same transaction and moves the client's data_version on, so an upload that was read
before the edit is refused as stale. Updates and archiving need a reason. Nothing is hard
deleted: archiving is a soft delete.

An audit row holds the changed non-text fields and the names of the text fields that changed,
never the text itself (a reconciliation note is internal and may hold anything).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.advisory import ActionItem, DataRequest, ReconciliationNote, ReviewNote
from app.models.client import Client
from app.models.user import User
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import IST, _lock_user
from app.services.holders import _live_client

SHORT = 120  # characters of a name kept in an audit row


@dataclass(frozen=True)
class Spec:
    model: Any
    label: str  # the column that names the record
    fields: tuple[str, ...]  # columns a caller may set
    text: frozenset[str]  # free text: never copied into an audit row
    required: frozenset[str]


SPECS: dict[str, Spec] = {
    "review_note": Spec(
        ReviewNote, "theme",
        ("theme", "scope", "observation", "direction", "priority", "meeting_date",
         "next_review_date", "status"),
        frozenset({"scope", "observation", "direction"}), frozenset({"theme", "status"}),
    ),
    "action_item": Spec(
        ActionItem, "title",
        ("title", "detail", "review_note_id", "owner_user_id", "owner_text", "timing", "due_date",
         "priority", "status"),
        frozenset({"detail", "owner_text", "timing"}), frozenset({"title", "status"}),
    ),
    "data_request": Spec(
        DataRequest, "item",
        ("item", "requested_on", "due_date", "status", "resolved_on"),
        frozenset(), frozenset({"item", "status"}),
    ),
    "reconciliation_note": Spec(
        ReconciliationNote, "topic",
        ("topic", "account_id", "related_sheet", "discrepancy_type", "note", "resolution",
         "resolved_on"),
        frozenset({"topic", "note", "resolution", "related_sheet", "discrepancy_type"}),
        frozenset({"topic", "note"}),
    ),
}  # fmt: skip


def _now() -> datetime:
    return datetime.now(UTC)


def _today() -> date:
    return _now().astimezone(IST).date()


def _invalid(message: str, name: str, code: str = "INVALID") -> AppError:
    return AppError(400, message, [{"code": code, "field": _camel(name)}])


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _clean(spec: Spec, values: dict[str, Any]) -> dict[str, Any]:
    """Text is trimmed; a required text may not be blank; an optional text sent blank is cleared."""
    out: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, str):
            value = value.strip()
            if not value:
                if key in spec.required:
                    raise _invalid("This field is required.", key, "REQUIRED")
                value = None
        elif value is None and key in spec.required:
            raise _invalid("This field is required.", key, "REQUIRED")
        out[key] = value
    return out


async def _prepare(
    db: AsyncSession, client: Client, entity: str, values: dict[str, Any], now: datetime,
    current: Any = None,
) -> None:  # fmt: skip
    """Checks that need the database and the columns that are derived from others."""
    if entity == "action_item":
        if values.get("review_note_id") is not None:
            note = await db.get(ReviewNote, values["review_note_id"])
            if note is None or note.is_deleted or note.client_id != client.id:
                raise _invalid("That is not a review note of this client.", "review_note_id")
        if values.get("owner_user_id") is not None:
            user = await db.get(User, values["owner_user_id"])
            if user is None or not user.is_active:
                raise _invalid("The owner must be an active user.", "owner_user_id")
            values["owner_text"] = None  # a user replaces free text
        elif values.get("owner_text") is not None and "owner_user_id" not in values:
            values["owner_user_id"] = None
        if "status" in values and (current is None or values["status"] != current.status):
            values["completed_at"] = now if values["status"] == "done" else None
    elif entity == "data_request":
        moved = current is None or values.get("status") != current.status
        if "status" in values and "resolved_on" not in values and moved:
            done = values["status"] in ("received", "closed")
            was_done = current is not None and current.status in ("received", "closed")
            if done and was_done:
                pass  # received -> closed keeps the date it was first resolved
            else:
                values["resolved_on"] = _today() if done else None
    elif entity == "reconciliation_note":
        if values.get("account_id") is not None:
            account = await db.get(Account, values["account_id"])
            if account is None or account.is_deleted or account.client_id != client.id:
                raise _invalid("That is not an account of this client.", "account_id")
        if "resolved_on" in values:
            day = values.pop("resolved_on")
            values["resolved_at"] = (
                datetime(day.year, day.month, day.day, tzinfo=IST) if day is not None else None
            )


def _shown(entity: str, values: dict[str, Any]) -> set[str]:
    """The names to audit: derived columns stand for the field they come from."""
    out = {k for k in values if k not in ("completed_at", "resolved_at")}
    if entity == "reconciliation_note" and "resolved_at" in values:
        out.add("resolved_on")
    return out


def _state(spec: Spec, obj: Any, keys: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in keys:
        if key in spec.text:
            continue
        column = "resolved_at" if key == "resolved_on" and spec.model is ReconciliationNote else key
        value = _iso(getattr(obj, column, None))
        out[key] = value[:SHORT] if isinstance(value, str) else value
    return out


def _event(
    ctx: RequestInfo, auth: AuthContext, kind: str, entity: str, obj: Any,
    before: dict[str, Any] | None, after: dict[str, Any] | None, reason: str | None,
) -> AuditEvent:  # fmt: skip
    return AuditEvent(
        event_type=kind, entity_type=entity, entity_id=obj.id, client_id=obj.client_id,
        user_id=auth.user.id, session_id=auth.session.id, before_state=before,
        after_state=after, reason=reason, ip_address=ctx.ip_address,
        user_agent=ctx.user_agent, request_id=ctx.request_id,
    )  # fmt: skip


async def _begin(db: AsyncSession, auth: AuthContext, client_id: uuid.UUID) -> Client:
    await _lock_user(db, auth.user.id)
    return await _live_client(db, client_id, lock=True)


async def _load(db: AsyncSession, client_id: uuid.UUID, entity: str, item_id: uuid.UUID) -> Any:
    model = SPECS[entity].model
    obj = await db.get(model, item_id, populate_existing=True)
    if obj is None or obj.is_deleted or obj.client_id != client_id:
        raise AppError(404, "Not found.")
    return obj


async def _bump(db: AsyncSession, client: Client) -> None:
    # Added in SQL so two writers at once cannot both store the same next number.
    await db.execute(
        sa_update(Client).where(Client.id == client.id).values(data_version=Client.data_version + 1)
    )
    await db.refresh(client)


def _present(spec: Spec, values: dict[str, Any]) -> dict[str, Any]:
    names = set(spec.fields)
    extra = {k for k in values if k not in names}
    if extra:
        raise AppError(400, f"These fields cannot be set: {', '.join(sorted(extra))}.")
    return values


async def list_items(db: AsyncSession, client_id: uuid.UUID, entity: str) -> list[dict[str, Any]]:
    await _live_client(db, client_id)
    model = SPECS[entity].model
    rows = (
        await db.execute(
            select(model)
            .where(model.client_id == client_id, model.is_deleted.is_(False))
            .order_by(model.created_at.desc(), model.id)
        )
    ).scalars()
    return [await view(db, entity, row) for row in rows]


async def get_item(
    db: AsyncSession, client_id: uuid.UUID, entity: str, item_id: uuid.UUID
) -> dict[str, Any]:
    await _live_client(db, client_id)
    return await view(db, entity, await _load(db, client_id, entity, item_id))


async def create(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID, entity: str,
    values: dict[str, Any],
) -> dict[str, Any]:  # fmt: skip
    spec = SPECS[entity]
    values = _clean(spec, _present(spec, dict(values)))
    client = await _begin(db, auth, client_id)
    now = _now()
    # A new record has a status; the default comes from the column.
    await _prepare(db, client, entity, values, now)
    obj = spec.model(id=uuid.uuid4(), client_id=client_id, created_by=auth.user.id, **values)
    db.add(obj)
    await db.flush()
    await db.refresh(obj)  # the columns the database filled in
    await _bump(db, client)
    # The first status is always recorded: the status history starts with it.
    keys = sorted(_shown(entity, values) | ({"status"} & set(spec.fields)))
    after = _state(spec, obj, keys)
    after["textSet"] = sorted(k for k in values if k in spec.text and values[k] is not None)
    await write_audit(db, _event(ctx, auth, "CREATE", entity, obj, None, after, None))
    await db.commit()
    return await view(db, entity, obj)


async def update(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID, entity: str,
    item_id: uuid.UUID, changes: dict[str, Any], reason: str,
) -> dict[str, Any]:  # fmt: skip
    spec = SPECS[entity]
    changes = _clean(spec, _present(spec, dict(changes)))
    client = await _begin(db, auth, client_id)
    obj = await _load(db, client_id, entity, item_id)
    now = _now()
    await _prepare(db, client, entity, changes, now, obj)
    real = {k: v for k, v in changes.items() if getattr(obj, k, None) != v}
    keys = sorted(_shown(entity, real))
    if not real:
        return await view(db, entity, obj)
    before = _state(spec, obj, keys)
    for key, value in real.items():
        setattr(obj, key, value)
    obj.updated_at, obj.updated_by = now, auth.user.id
    await db.flush()
    await _bump(db, client)
    after = _state(spec, obj, keys)
    texts = sorted(k for k in keys if k in spec.text)
    if texts:
        after["textChanged"] = texts
    await write_audit(db, _event(ctx, auth, "UPDATE", entity, obj, before, after, reason))
    await db.commit()
    return await view(db, entity, obj)


async def archive(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID, entity: str,
    item_id: uuid.UUID, reason: str,
) -> None:  # fmt: skip
    spec = SPECS[entity]
    client = await _begin(db, auth, client_id)
    obj = await _load(db, client_id, entity, item_id)
    now = _now()
    obj.is_deleted, obj.deleted_at = True, now
    obj.deleted_by, obj.deleted_reason = auth.user.id, reason
    unlinked: list[ActionItem] = []
    if entity == "review_note":  # no live action keeps pointing at an archived note
        for action in (
            await db.execute(
                select(ActionItem).where(
                    ActionItem.review_note_id == obj.id, ActionItem.is_deleted.is_(False)
                )
            )
        ).scalars():
            action.review_note_id = None
            action.updated_at, action.updated_by = now, auth.user.id
            unlinked.append(action)
    await db.flush()
    await _bump(db, client)
    label = str(getattr(obj, spec.label) or "")[:SHORT]
    before = {spec.label: label}
    if entity == "reconciliation_note":
        before = {}  # internal notes: not even the topic is copied
    await write_audit(db, _event(ctx, auth, "DELETE", entity, obj, before, None, reason))
    for action in unlinked:
        await write_audit(
            db,
            _event(
                ctx,
                auth,
                "UPDATE",
                "action_item",
                action,
                {"reviewNoteId": str(obj.id)},
                {"reviewNoteId": None},
                reason,
            ),
        )
    await db.commit()


async def view(db: AsyncSession, entity: str, obj: Any) -> dict[str, Any]:
    spec = SPECS[entity]
    out: dict[str, Any] = {
        "id": str(obj.id),
        "createdAt": _iso(obj.created_at),
        "updatedAt": _iso(obj.updated_at),
        "fromUpload": obj.upload_id is not None,
    }
    for key in spec.fields:
        if key == "resolved_on" and entity == "reconciliation_note":
            out["resolvedOn"] = (
                obj.resolved_at.astimezone(IST).date().isoformat() if obj.resolved_at else None
            )
            continue
        out[_camel(key)] = _iso(getattr(obj, key))
    if entity == "action_item":
        out["completedAt"] = _iso(obj.completed_at)
        owner = await db.get(User, obj.owner_user_id) if obj.owner_user_id else None
        out["ownerName"] = owner.full_name if owner else obj.owner_text
    if entity == "reconciliation_note":
        account = await db.get(Account, obj.account_id) if obj.account_id else None
        out["accountCode"] = account.account_code if account else None
    return out
