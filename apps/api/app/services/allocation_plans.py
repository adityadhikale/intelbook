"""Allocation plans edited in the portal (PLAN.md §17, §18.8). A plan is one name on one date
and has versions: changing its lines makes a new version (the live one becomes superseded),
exactly as an upload does; changing only its notes or status edits it in place. The plan's name
and date do not change. Every change is audited and moves the client's data_version on;
updates and archiving need a reason.

A client has one active plan per name (M7): the one with the newest date. An active plan with a
newer date marks the earlier one superseded; a draft does so only once it is made active.
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.advisory import AllocationPlan, AllocationPlanLine
from app.models.holder import Holder
from app.models.instrument import ASSET_CLASSES
from app.models.product import Product
from app.services.advisory_crud import _begin, _bump, _event, _iso
from app.services.audit import write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.holders import _live_client
from app.template.normalise import name_key

PCT_LIMIT = Decimal(1000)  # Numeric(9, 6)
AMOUNT_LIMIT = Decimal(10) ** 15  # Numeric(20, 4), with room


def _invalid(message: str, field: str = "lines") -> AppError:
    return AppError(400, message, [{"code": "INVALID", "field": field}])


def _name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        raise _invalid("Give the plan a name.", "planName")
    return name


def _dec(value: Decimal | None, places: int) -> Decimal | None:
    return None if value is None else value.quantize(Decimal(1).scaleb(-places))


def _signature(line: dict[str, Any]) -> tuple[Any, ...]:
    return (
        line.get("product_id"), line.get("asset_class"), line.get("holder_id"),
        line.get("account_id"), _dec(line.get("target_amount_inr"), 4),
        _dec(line.get("target_pct"), 6), _dec(line.get("expected_return_pct"), 6),
        line.get("line_type"), line.get("deployment_timeline"), line.get("deploy_by_date"),
        line.get("status") or "planned", line.get("notes"),
    )  # fmt: skip


def same_lines(old: list[AllocationPlanLine], new: list[AllocationPlanLine]) -> bool:
    """The same lines, in any order."""

    def signatures(lines: list[AllocationPlanLine]) -> Counter[tuple[Any, ...]]:
        return Counter(_signature(vars(line)) for line in lines)

    return signatures(old) == signatures(new)


async def _check_lines(
    db: AsyncSession, client_id: uuid.UUID, lines: list[dict[str, Any]], *, references: bool = True
) -> list[dict[str, Any]]:
    if not lines:
        raise _invalid("A plan needs at least one line.")
    out: list[dict[str, Any]] = []
    for number, raw in enumerate(lines, start=1):
        line = dict(raw)
        where = f"Line {number}"
        product_id, asset = line.get("product_id"), line.get("asset_class")
        if (product_id is None) == (asset is None):
            raise _invalid(f"{where}: give a product or an asset class, not both and not neither.")
        if asset is not None:
            asset = str(asset).strip().lower()
            if asset not in ASSET_CLASSES:
                raise _invalid(f"{where}: {asset} is not an asset class.")
            line["asset_class"] = asset
        if references and product_id is not None:
            product = await db.get(Product, product_id)
            if product is None or product.is_deleted:
                raise _invalid(f"{where}: that product does not exist.")
        if references and line.get("holder_id") is not None:
            holder = await db.get(Holder, line["holder_id"])
            if holder is None or holder.is_deleted or holder.client_id != client_id:
                raise _invalid(f"{where}: that is not a holder of this client.")
        if references and line.get("account_id") is not None:
            account = await db.get(Account, line["account_id"])
            if account is None or account.is_deleted or account.client_id != client_id:
                raise _invalid(f"{where}: that is not an account of this client.")
        amount, pct = line.get("target_amount_inr"), line.get("target_pct")
        if amount is None and pct is None:
            raise _invalid(f"{where}: give a target amount or a target %.")
        for label, value, limit in (
            ("Target amount", amount, AMOUNT_LIMIT), ("Target %", pct, PCT_LIMIT),
            ("Expected return %", line.get("expected_return_pct"), PCT_LIMIT),
        ):  # fmt: skip
            if value is not None and not (Decimal(0) <= value < limit):
                raise _invalid(f"{where}: {label} is out of range.")
        for key in ("deployment_timeline", "notes"):
            if isinstance(line.get(key), str):
                line[key] = line[key].strip() or None
        line.setdefault("status", "planned")
        out.append(line)
    return out


async def _versions(
    db: AsyncSession, client_id: uuid.UUID, name: str, day: date
) -> list[AllocationPlan]:
    """Every version of the plan, deleted ones too (the version number is unique among all)."""
    same_day = (
        await db.execute(
            select(AllocationPlan).where(
                AllocationPlan.client_id == client_id, AllocationPlan.plan_date == day
            )
        )
    ).scalars()
    return [p for p in same_day if name_key(p.plan_name) == name_key(name)]


async def _active(db: AsyncSession, client_id: uuid.UUID, name: str) -> list[AllocationPlan]:
    """The active plans of this name on any date, oldest first."""
    rows = (
        await db.execute(
            select(AllocationPlan)
            .where(
                AllocationPlan.client_id == client_id,
                AllocationPlan.is_deleted.is_(False),
                AllocationPlan.status == "active",
            )
            .order_by(AllocationPlan.plan_date, AllocationPlan.version_num)
        )
    ).scalars()
    return [p for p in rows if name_key(p.plan_name) == name_key(name)]


async def newer_active(
    db: AsyncSession, client_id: uuid.UUID, name: str, day: date
) -> list[AllocationPlan]:
    return [p for p in await _active(db, client_id, name) if p.plan_date > day]


async def _refuse_older(db: AsyncSession, client_id: uuid.UUID, name: str, day: date) -> None:
    newer = await newer_active(db, client_id, name, day)
    if newer:
        raise AppError(
            409,
            f"The active plan with this name is dated {newer[-1].plan_date:%d-%b-%Y}, which is "
            "newer. Save this one as a draft, or archive the newer plan first.",
            [{"code": "NEWER_PLAN", "field": "planDate"}],
        )


async def keep_newest(
    db: AsyncSession, client_id: uuid.UUID, name: str, user_id: uuid.UUID, now: datetime
) -> list[tuple[AllocationPlan, dict[str, Any], dict[str, Any]]]:
    """Mark every active plan of this name but the newest superseded. Returns each with its
    state before and after, for the caller to audit."""
    active = await _active(db, client_id, name)
    out = []
    for plan in active[:-1]:
        plan.status, plan.updated_at, plan.updated_by = "superseded", now, user_id
        shown = {"plan_date": plan.plan_date.isoformat(), "version": plan.version_num}
        out.append(
            (
                plan,
                {**shown, "status": "active"},
                {**shown, "status": "superseded", "supersededBy": str(active[-1].id)},
            )
        )
    await db.flush()
    return out


LINE_KEY = ("product_id", "asset_class", "holder_id", "account_id")


async def line_status_changes(
    db: AsyncSession, before: list[AllocationPlanLine], after: list[AllocationPlanLine]
) -> list[dict[str, Any]]:
    """Which lines moved to another status between two versions. Lines are paired by what they
    are for; several for the same thing are paired in their order."""

    def keyed(lines: list[AllocationPlanLine]) -> dict[tuple[Any, ...], AllocationPlanLine]:
        out: dict[tuple[Any, ...], AllocationPlanLine] = {}
        seen: dict[tuple[Any, ...], int] = {}
        for line in lines:
            key = tuple(getattr(line, name) for name in LINE_KEY)
            seen[key] = seen.get(key, 0) + 1
            out[(*key, seen[key])] = line
        return out

    old = keyed(before)
    out = []
    for key, line in keyed(after).items():
        was = old.get(key)
        if was is None or was.status == (line.status or "planned"):
            continue
        product = await db.get(Product, line.product_id) if line.product_id else None
        out.append(
            {
                "target": product.name if product else line.asset_class,
                "from": was.status,
                "to": line.status or "planned",
            }
        )
    return out


def _add_lines(plan: AllocationPlan, lines: list[dict[str, Any]], auth: AuthContext) -> list[Any]:
    # Lines saved together get distinct times, so they list in the order they were given.
    start = datetime.now(UTC)
    return [
        AllocationPlanLine(
            id=uuid.uuid4(), plan_id=plan.id, created_by=auth.user.id,
            created_at=start + timedelta(microseconds=i), **line,
        )
        for i, line in enumerate(lines)
    ]  # fmt: skip


async def _live_lines(db: AsyncSession, plan_id: uuid.UUID) -> list[AllocationPlanLine]:
    return list(
        (
            await db.execute(
                select(AllocationPlanLine)
                .where(
                    AllocationPlanLine.plan_id == plan_id, AllocationPlanLine.is_deleted.is_(False)
                )
                .order_by(AllocationPlanLine.created_at, AllocationPlanLine.id)
            )
        ).scalars()
    )


async def view(db: AsyncSession, plan: AllocationPlan) -> dict[str, Any]:
    products = {p.id: p.name for p in (await db.execute(select(Product))).scalars()}
    holders = {
        h.id: h.holder_code
        for h in (
            await db.execute(select(Holder).where(Holder.client_id == plan.client_id))
        ).scalars()
    }
    accounts = {
        a.id: a.account_code
        for a in (
            await db.execute(select(Account).where(Account.client_id == plan.client_id))
        ).scalars()
    }
    lines = [
        {
            "id": str(x.id),
            "productId": _iso(x.product_id),
            "productName": products.get(x.product_id) if x.product_id else None,
            "assetClass": x.asset_class,
            "holderId": _iso(x.holder_id),
            "holderCode": holders.get(x.holder_id) if x.holder_id else None,
            "accountId": _iso(x.account_id),
            "accountCode": accounts.get(x.account_id) if x.account_id else None,
            "targetAmountInr": None
            if x.target_amount_inr is None
            else format(x.target_amount_inr, "f"),
            "targetPct": None if x.target_pct is None else format(x.target_pct, "f"),
            "expectedReturnPct": (
                None if x.expected_return_pct is None else format(x.expected_return_pct, "f")
            ),
            "lineType": x.line_type,
            "deploymentTimeline": x.deployment_timeline,
            "deployByDate": _iso(x.deploy_by_date),
            "status": x.status,
            "notes": x.notes,
        }
        for x in await _live_lines(db, plan.id)
    ]
    return {
        "id": str(plan.id),
        "planName": plan.plan_name,
        "planDate": plan.plan_date.isoformat(),
        "versionNum": plan.version_num,
        "status": plan.status,
        "notes": plan.notes,
        "createdAt": _iso(plan.created_at),
        "updatedAt": _iso(plan.updated_at),
        "fromUpload": plan.upload_id is not None,
        "lines": lines,
    }


async def list_plans(
    db: AsyncSession, client_id: uuid.UUID, include_superseded: bool
) -> list[dict[str, Any]]:
    await _live_client(db, client_id)
    query = select(AllocationPlan).where(
        AllocationPlan.client_id == client_id, AllocationPlan.is_deleted.is_(False)
    )
    if not include_superseded:
        query = query.where(AllocationPlan.status != "superseded")
    rows = (
        await db.execute(
            query.order_by(
                AllocationPlan.plan_date.desc(),
                AllocationPlan.plan_name,
                AllocationPlan.version_num.desc(),
            )
        )
    ).scalars()
    return [await view(db, p) for p in rows]


async def _load(db: AsyncSession, client_id: uuid.UUID, plan_id: uuid.UUID) -> AllocationPlan:
    plan = await db.get(AllocationPlan, plan_id, populate_existing=True)
    if plan is None or plan.is_deleted or plan.client_id != client_id:
        raise AppError(404, "Plan not found.")
    return plan


async def get_plan(db: AsyncSession, client_id: uuid.UUID, plan_id: uuid.UUID) -> dict[str, Any]:
    await _live_client(db, client_id)
    return await view(db, await _load(db, client_id, plan_id))


async def create_plan(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID, *,
    plan_name: str, plan_date: date, status: str, notes: str | None, lines: list[dict[str, Any]],
) -> dict[str, Any]:  # fmt: skip
    name = _name(plan_name)
    client = await _begin(db, auth, client_id)
    versions = await _versions(db, client_id, name, plan_date)
    if any(v.status != "superseded" and not v.is_deleted for v in versions):
        raise AppError(
            409, "A plan with this name and date already exists. Edit it instead.",
            [{"code": "DUPLICATE", "field": "planName"}],
        )  # fmt: skip
    if status == "active":
        await _refuse_older(db, client_id, name, plan_date)
    checked = await _check_lines(db, client_id, lines)
    plan = AllocationPlan(
        id=uuid.uuid4(), client_id=client_id, plan_name=name, plan_date=plan_date,
        version_num=max((v.version_num for v in versions), default=0) + 1, status=status,
        notes=(notes or "").strip() or None, created_by=auth.user.id,
    )  # fmt: skip
    db.add(plan)
    await db.flush()
    db.add_all(_add_lines(plan, checked, auth))
    await db.flush()
    await db.refresh(plan)
    replaced = await keep_newest(db, client_id, name, auth.user.id, datetime.now(UTC))
    await _bump(db, client)
    after = {
        "plan": name, "plan_date": plan_date.isoformat(), "version": plan.version_num,
        "status": status, "lines": len(checked),
    }  # fmt: skip
    await write_audit(db, _event(ctx, auth, "CREATE", "allocation_plan", plan, None, after, None))
    await _audit_replaced(db, ctx, auth, replaced)
    await db.commit()
    return await view(db, plan)


async def _audit_replaced(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext,
    replaced: list[tuple[AllocationPlan, dict[str, Any], dict[str, Any]]],
) -> None:  # fmt: skip
    for old, was, now in replaced:
        await write_audit(
            db,
            _event(ctx, auth, "UPDATE", "allocation_plan", old, was, now,
                   "Replaced by a plan with a newer date"),
        )  # fmt: skip


async def update_plan(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID,
    plan_id: uuid.UUID, changes: dict[str, Any], reason: str,
) -> dict[str, Any]:  # fmt: skip
    client = await _begin(db, auth, client_id)
    plan = await _load(db, client_id, plan_id)
    if plan.status == "superseded":
        raise AppError(409, "This version was replaced. Edit the current version.")
    now = datetime.now(UTC)
    before = {"status": plan.status, "version": plan.version_num}
    notes_changed = "notes" in changes and ((changes["notes"] or "").strip() or None) != plan.notes
    status_changed = changes.get("status") not in (None, plan.status)
    new_lines: list[dict[str, Any]] | None = None
    if changes.get("lines") is not None:
        # Lines that are unchanged are not checked against today's records: a plan may still
        # point at something archived since, and its notes and status must stay editable.
        checked = await _check_lines(db, client_id, changes["lines"], references=False)
        held = [
            {
                "product_id": x.product_id, "asset_class": x.asset_class,
                "holder_id": x.holder_id, "account_id": x.account_id,
                "target_amount_inr": x.target_amount_inr, "target_pct": x.target_pct,
                "expected_return_pct": x.expected_return_pct, "line_type": x.line_type,
                "deployment_timeline": x.deployment_timeline, "deploy_by_date": x.deploy_by_date,
                "status": x.status, "notes": x.notes,
            }
            for x in await _live_lines(db, plan.id)
        ]  # fmt: skip
        if sorted(map(repr, map(_signature, checked))) != sorted(map(repr, map(_signature, held))):
            new_lines = await _check_lines(db, client_id, changes["lines"])
    if not (notes_changed or status_changed or new_lines is not None):
        return await view(db, plan)

    notes = (changes["notes"] or "").strip() or None if "notes" in changes else plan.notes
    status = changes.get("status") or plan.status
    if status == "active" and plan.status != "active":
        await _refuse_older(db, client_id, plan.plan_name, plan.plan_date)
    target = plan
    after: dict[str, Any] = {}
    made: list[Any] = []
    if new_lines is not None:
        versions = await _versions(db, client_id, plan.plan_name, plan.plan_date)
        old_lines = await _live_lines(db, plan.id)
        plan.status, plan.updated_at, plan.updated_by = "superseded", now, auth.user.id
        await db.flush()  # one live version per plan name and date
        target = AllocationPlan(
            id=uuid.uuid4(), client_id=client_id, plan_name=plan.plan_name,
            plan_date=plan.plan_date, version_num=max(v.version_num for v in versions) + 1,
            status=status, notes=notes, created_by=auth.user.id,
        )  # fmt: skip
        db.add(target)
        await db.flush()
        made = _add_lines(target, new_lines, auth)
        db.add_all(made)
        after = {"version": target.version_num, "lines": len(new_lines), "supersedes": str(plan.id)}
        if moved := await line_status_changes(db, old_lines, made):
            after["lineStatus"] = moved
    else:
        plan.status, plan.notes = status, notes
        plan.updated_at, plan.updated_by = now, auth.user.id
    await db.flush()
    await db.refresh(target)
    for line in made:
        db.expire(line)  # shown as stored, like every other read of a plan
    replaced = await keep_newest(db, client_id, plan.plan_name, auth.user.id, now)
    await _bump(db, client)
    after.update({"status": target.status, "notesChanged": notes_changed})
    await write_audit(
        db, _event(ctx, auth, "UPDATE", "allocation_plan", target, before, after, reason)
    )
    await _audit_replaced(db, ctx, auth, replaced)
    await db.commit()
    return await view(db, target)


async def archive_plan(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client_id: uuid.UUID,
    plan_id: uuid.UUID, reason: str,
) -> None:  # fmt: skip
    client = await _begin(db, auth, client_id)
    plan = await _load(db, client_id, plan_id)
    now = datetime.now(UTC)
    everything: list[Any] = [plan, *await _live_lines(db, plan.id)]
    for obj in everything:
        obj.is_deleted, obj.deleted_at = True, now
        obj.deleted_by, obj.deleted_reason = auth.user.id, reason
    await db.flush()
    await _bump(db, client)
    before = {"plan": plan.plan_name[:120], "version": plan.version_num}
    await write_audit(
        db, _event(ctx, auth, "DELETE", "allocation_plan", plan, before, None, reason)
    )
    await db.commit()
