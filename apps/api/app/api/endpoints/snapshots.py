"""Snapshot versions of an account (PLAN.md §17, Journey 7): timeline, one version, the
difference between two, and restore (Admin, with a reason)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import (
    OUT,
    ApiModel,
    Envelope,
    SnapshotDetailOut,
    SnapshotDiffOut,
    SnapshotOut,
)
from app.core.envelope import ok
from app.services import snapshots as service

router = APIRouter(tags=["snapshots"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]


class RestoreBody(ApiModel):
    reason: Annotated[str, Field(min_length=3, max_length=1000)]


@router.get("/accounts/{account_id}/snapshots", response_model=Envelope[list[SnapshotOut]], **OUT)
async def snapshot_timeline(account_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await service.timeline(db, account_id))


@router.get("/snapshots/diff", response_model=Envelope[SnapshotDiffOut], **OUT)
async def snapshot_diff(
    auth: Reader,
    db: DbSession,
    from_id: Annotated[uuid.UUID, Field(alias="from")],
    to_id: Annotated[uuid.UUID, Field(alias="to")],
) -> Any:
    return ok(await service.diff(db, from_id, to_id))


@router.get("/snapshots/{snapshot_id}", response_model=Envelope[SnapshotDetailOut], **OUT)
async def get_snapshot(snapshot_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await service.detail(db, snapshot_id))


@router.post("/snapshots/{snapshot_id}/restore", response_model=Envelope[SnapshotOut], **OUT)
async def restore_snapshot(
    snapshot_id: uuid.UUID, body: RestoreBody, request: Request, auth: Admin, db: DbSession
) -> Any:
    data = await service.restore(db, request_info(request), auth, snapshot_id, body.reason.strip())
    return ok(data, "Version restored as a new version.")
