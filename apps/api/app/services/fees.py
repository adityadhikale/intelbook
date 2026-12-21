"""Fee schedules (PLAN.md M8): effective-dated fee terms, append-only.

A change never edits a row: it closes the open row (effective_to = the new effective_from)
and adds a new one, so the history shows what applied when. Scopes: the product's default,
one client investment's own terms, and CREST's own advisory fee for a client.

The caller locks the parent (the product or the investment) FOR UPDATE first, so two changes
to the same terms are taken one after the other; a unique index on the open row backs it up.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.product import FeeSchedule
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import _constraint
from app.services.products import invalid

logger = logging.getLogger("intelbook.fees")

OPEN_CONSTRAINT = "uq_ib_fee_schedules_open"
PERCENTS = ("operation_fee_pct", "management_fee_pct", "performance_fee_pct", "hurdle_pct")


def _pct(value: Decimal | None, name: str) -> Decimal | None:
    if value is not None and not (Decimal(0) <= value <= Decimal(100)):
        raise invalid("A percentage must be between 0 and 100.", name)
    return value


def fee_summary(row: FeeSchedule) -> dict[str, Any]:
    return {
        "scope": row.scope,
        "scope_id": str(row.scope_id),
        "fee_party": row.fee_party,
        "operation_fee_pct": row.operation_fee_pct,
        "management_fee_pct": row.management_fee_pct,
        "performance_fee_pct": row.performance_fee_pct,
        "hurdle_pct": row.hurdle_pct,
        "high_water_mark": row.high_water_mark,
        "catch_up": row.catch_up,
        "crystallisation": row.crystallisation,
        "effective_from": row.effective_from,
        "effective_to": row.effective_to,
        "notes": row.notes,
    }


async def list_fees(db: AsyncSession, scope: str, scope_ids: list[uuid.UUID]) -> list[FeeSchedule]:
    if not scope_ids:
        return []
    rows = await db.execute(
        select(FeeSchedule)
        .where(
            FeeSchedule.scope == scope,
            FeeSchedule.scope_id.in_(scope_ids),
            FeeSchedule.is_deleted.is_(False),
        )
        .order_by(FeeSchedule.effective_from.desc(), FeeSchedule.created_at.desc())
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def add_fee_schedule(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    *,
    scope: str,
    scope_id: uuid.UUID,
    client_id: uuid.UUID | None,
    fee_party: str,
    operation_fee_pct: Decimal | None,
    management_fee_pct: Decimal | None,
    performance_fee_pct: Decimal | None,
    hurdle_pct: Decimal | None,
    high_water_mark: bool,
    catch_up: bool,
    crystallisation: str | None,
    effective_from: date,
    approved: bool,
    notes: str | None,
    commit: bool = True,
) -> FeeSchedule:
    """Close the open terms of this party and scope, and add the new row (commits)."""
    values = {
        "operation_fee_pct": operation_fee_pct,
        "management_fee_pct": management_fee_pct,
        "performance_fee_pct": performance_fee_pct,
        "hurdle_pct": hurdle_pct,
    }
    for name in PERCENTS:
        _pct(values[name], name)
    if all(v is None for v in values.values()):
        raise invalid("Enter at least one fee percentage.", "management_fee_pct")
    previous = (
        await db.execute(
            select(FeeSchedule)
            .where(
                FeeSchedule.scope == scope,
                FeeSchedule.scope_id == scope_id,
                FeeSchedule.fee_party == fee_party,
                FeeSchedule.effective_to.is_(None),
                FeeSchedule.is_deleted.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    closes: dict[str, Any] | None = None
    if previous is not None:
        if effective_from <= previous.effective_from:
            raise AppError(
                409,
                "Effective From must be after the start of the current terms "
                f"({previous.effective_from.isoformat()}).",
                [{"code": "INVALID", "field": "effectiveFrom"}],
            )
        previous.effective_to = effective_from
        previous.updated_by = auth.user.id
        previous.updated_at = datetime.now(UTC)
        closes = {"closed_row": str(previous.id), "closed_effective_to": effective_from}
    row = FeeSchedule(
        id=uuid.uuid4(),
        scope=scope,
        scope_id=scope_id,
        fee_party=fee_party,
        **values,
        high_water_mark=high_water_mark,
        catch_up=catch_up,
        crystallisation=crystallisation,
        effective_from=effective_from,
        notes=notes,
        approved_by=auth.user.id if approved else None,
        is_deleted=False,
        created_by=auth.user.id,
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _constraint(exc) == OPEN_CONSTRAINT:
            raise AppError(
                409, "These fee terms were changed by someone else. Reload and try again."
            ) from exc
        raise
    await db.refresh(row)
    await write_audit(
        db,
        AuditEvent(
            event_type="FEE_CHANGE",
            entity_type="fee_schedule",
            entity_id=row.id,
            client_id=client_id,
            user_id=auth.user.id,
            session_id=auth.session.id,
            after_state={**fee_summary(row), **(closes or {})},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )
    if commit:
        await db.commit()
    return row


def fee_view(row: FeeSchedule) -> dict[str, Any]:
    def num(value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    return {
        "id": str(row.id),
        "scope": row.scope,
        "scopeId": str(row.scope_id),
        "feeParty": row.fee_party,
        "operationFeePct": num(row.operation_fee_pct),
        "managementFeePct": num(row.management_fee_pct),
        "performanceFeePct": num(row.performance_fee_pct),
        "hurdlePct": num(row.hurdle_pct),
        "highWaterMark": row.high_water_mark,
        "catchUp": row.catch_up,
        "crystallisation": row.crystallisation,
        "effectiveFrom": row.effective_from.isoformat(),
        "effectiveTo": row.effective_to.isoformat() if row.effective_to else None,
        "isCurrent": row.effective_to is None,
        "approved": row.approved_by is not None,
        "notes": row.notes,
        "createdAt": row.created_at.isoformat(),
    }
