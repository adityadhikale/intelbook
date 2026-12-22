"""Advisory content of a client (PLAN.md §17): review notes, action items, allocation plans,
data requests and reconciliation notes. Read: every role, except reconciliation notes, which
are internal (Analyst and Admin only). Write and archive: Analyst and Admin."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from app.api.advisory_schemas import (
    ActionItemCreate,
    ActionItemOut,
    ActionItemUpdate,
    DataRequestCreate,
    DataRequestOut,
    DataRequestUpdate,
    PlanCreate,
    PlanOut,
    PlanUpdate,
    ReasonBody,
    ReconciliationNoteCreate,
    ReconciliationNoteOut,
    ReconciliationNoteUpdate,
    ReviewNoteCreate,
    ReviewNoteOut,
    ReviewNoteUpdate,
)
from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, Envelope
from app.core.envelope import ok
from app.services import advisory_crud as crud
from app.services import allocation_plans as plans

router = APIRouter(tags=["advisory"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]


def _fields(body: Any, *drop: str) -> dict[str, Any]:
    return {n: getattr(body, n) for n in body.model_fields_set if n not in drop}


# --- Review notes -------------------------------------------------------------------------


@router.get(
    "/clients/{client_id}/review-notes", response_model=Envelope[list[ReviewNoteOut]], **OUT
)
async def list_review_notes(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await crud.list_items(db, client_id, "review_note"))


@router.post(
    "/clients/{client_id}/review-notes",
    response_model=Envelope[ReviewNoteOut],
    status_code=201,
    **OUT,
)
async def create_review_note(
    client_id: uuid.UUID, body: ReviewNoteCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    data = await crud.create(
        db, request_info(request), auth, client_id, "review_note", _fields(body)
    )
    return ok(data, "Review note added.")


@router.get(
    "/clients/{client_id}/review-notes/{item_id}", response_model=Envelope[ReviewNoteOut], **OUT
)
async def get_review_note(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    return ok(await crud.get_item(db, client_id, "review_note", item_id))


@router.put(
    "/clients/{client_id}/review-notes/{item_id}", response_model=Envelope[ReviewNoteOut], **OUT
)
async def update_review_note(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ReviewNoteUpdate, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    data = await crud.update(
        db, request_info(request), auth, client_id, "review_note", item_id,
        _fields(body, "reason"), body.reason.strip(),
    )  # fmt: skip
    return ok(data, "Review note saved.")


@router.delete("/clients/{client_id}/review-notes/{item_id}", response_model=Envelope[None], **OUT)
async def archive_review_note(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ReasonBody, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    await crud.archive(
        db, request_info(request), auth, client_id, "review_note", item_id, body.reason.strip()
    )
    return ok(None, "Review note archived.")


# --- Action items -------------------------------------------------------------------------


@router.get(
    "/clients/{client_id}/action-items", response_model=Envelope[list[ActionItemOut]], **OUT
)
async def list_action_items(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await crud.list_items(db, client_id, "action_item"))


@router.post(
    "/clients/{client_id}/action-items",
    response_model=Envelope[ActionItemOut],
    status_code=201,
    **OUT,
)
async def create_action_item(
    client_id: uuid.UUID, body: ActionItemCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    data = await crud.create(
        db, request_info(request), auth, client_id, "action_item", _fields(body)
    )
    return ok(data, "Action added.")


@router.get(
    "/clients/{client_id}/action-items/{item_id}", response_model=Envelope[ActionItemOut], **OUT
)
async def get_action_item(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    return ok(await crud.get_item(db, client_id, "action_item", item_id))


@router.put(
    "/clients/{client_id}/action-items/{item_id}", response_model=Envelope[ActionItemOut], **OUT
)
async def update_action_item(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ActionItemUpdate, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    data = await crud.update(
        db, request_info(request), auth, client_id, "action_item", item_id,
        _fields(body, "reason"), body.reason.strip(),
    )  # fmt: skip
    return ok(data, "Action saved.")


@router.delete("/clients/{client_id}/action-items/{item_id}", response_model=Envelope[None], **OUT)
async def archive_action_item(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ReasonBody, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    await crud.archive(
        db, request_info(request), auth, client_id, "action_item", item_id, body.reason.strip()
    )
    return ok(None, "Action archived.")


# --- Data requests ------------------------------------------------------------------------


@router.get(
    "/clients/{client_id}/data-requests", response_model=Envelope[list[DataRequestOut]], **OUT
)
async def list_data_requests(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await crud.list_items(db, client_id, "data_request"))


@router.post(
    "/clients/{client_id}/data-requests",
    response_model=Envelope[DataRequestOut],
    status_code=201,
    **OUT,
)
async def create_data_request(
    client_id: uuid.UUID, body: DataRequestCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    data = await crud.create(
        db, request_info(request), auth, client_id, "data_request", _fields(body)
    )
    return ok(data, "Request added.")


@router.get(
    "/clients/{client_id}/data-requests/{item_id}", response_model=Envelope[DataRequestOut], **OUT
)
async def get_data_request(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    return ok(await crud.get_item(db, client_id, "data_request", item_id))


@router.put(
    "/clients/{client_id}/data-requests/{item_id}", response_model=Envelope[DataRequestOut], **OUT
)
async def update_data_request(
    client_id: uuid.UUID, item_id: uuid.UUID, body: DataRequestUpdate, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    data = await crud.update(
        db, request_info(request), auth, client_id, "data_request", item_id,
        _fields(body, "reason"), body.reason.strip(),
    )  # fmt: skip
    return ok(data, "Request saved.")


@router.delete("/clients/{client_id}/data-requests/{item_id}", response_model=Envelope[None], **OUT)
async def archive_data_request(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ReasonBody, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    await crud.archive(
        db, request_info(request), auth, client_id, "data_request", item_id, body.reason.strip()
    )
    return ok(None, "Request archived.")


# --- Reconciliation notes: internal, Analyst and Admin only -------------------------------------


@router.get(
    "/clients/{client_id}/reconciliation-notes",
    response_model=Envelope[list[ReconciliationNoteOut]], **OUT,
)  # fmt: skip
async def list_reconciliation_notes(client_id: uuid.UUID, auth: Writer, db: DbSession) -> Any:
    return ok(await crud.list_items(db, client_id, "reconciliation_note"))


@router.post(
    "/clients/{client_id}/reconciliation-notes",
    response_model=Envelope[ReconciliationNoteOut], status_code=201, **OUT,
)  # fmt: skip
async def create_reconciliation_note(
    client_id: uuid.UUID, body: ReconciliationNoteCreate, request: Request, auth: Writer,
    db: DbSession,
) -> Any:  # fmt: skip
    data = await crud.create(
        db, request_info(request), auth, client_id, "reconciliation_note", _fields(body)
    )
    return ok(data, "Note added.")


@router.get(
    "/clients/{client_id}/reconciliation-notes/{item_id}",
    response_model=Envelope[ReconciliationNoteOut], **OUT,
)  # fmt: skip
async def get_reconciliation_note(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Writer, db: DbSession
) -> Any:
    return ok(await crud.get_item(db, client_id, "reconciliation_note", item_id))


@router.put(
    "/clients/{client_id}/reconciliation-notes/{item_id}",
    response_model=Envelope[ReconciliationNoteOut], **OUT,
)  # fmt: skip
async def update_reconciliation_note(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ReconciliationNoteUpdate, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    data = await crud.update(
        db, request_info(request), auth, client_id, "reconciliation_note", item_id,
        _fields(body, "reason"), body.reason.strip(),
    )  # fmt: skip
    return ok(data, "Note saved.")


@router.delete(
    "/clients/{client_id}/reconciliation-notes/{item_id}", response_model=Envelope[None], **OUT
)
async def archive_reconciliation_note(
    client_id: uuid.UUID, item_id: uuid.UUID, body: ReasonBody, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    await crud.archive(
        db, request_info(request), auth, client_id, "reconciliation_note", item_id,
        body.reason.strip(),
    )  # fmt: skip
    return ok(None, "Note archived.")


# --- Allocation plans ---------------------------------------------------------------------


@router.get("/clients/{client_id}/allocation-plans", response_model=Envelope[list[PlanOut]], **OUT)
async def list_allocation_plans(
    client_id: uuid.UUID, auth: Reader, db: DbSession,
    include_superseded: Annotated[bool, Query(alias="includeSuperseded")] = False,
) -> Any:  # fmt: skip
    return ok(await plans.list_plans(db, client_id, include_superseded))


@router.post(
    "/clients/{client_id}/allocation-plans",
    response_model=Envelope[PlanOut],
    status_code=201,
    **OUT,
)
async def create_allocation_plan(
    client_id: uuid.UUID, body: PlanCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    data = await plans.create_plan(
        db, request_info(request), auth, client_id, plan_name=body.plan_name,
        plan_date=body.plan_date, status=body.status, notes=body.notes,
        lines=[line.model_dump() for line in body.lines],
    )  # fmt: skip
    return ok(data, "Plan added.")


@router.get(
    "/clients/{client_id}/allocation-plans/{plan_id}", response_model=Envelope[PlanOut], **OUT
)
async def get_allocation_plan(
    client_id: uuid.UUID, plan_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    return ok(await plans.get_plan(db, client_id, plan_id))


@router.put(
    "/clients/{client_id}/allocation-plans/{plan_id}", response_model=Envelope[PlanOut], **OUT
)
async def update_allocation_plan(
    client_id: uuid.UUID, plan_id: uuid.UUID, body: PlanUpdate, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    changes = _fields(body, "reason", "lines")
    if body.lines is not None:
        changes["lines"] = [line.model_dump() for line in body.lines]
    data = await plans.update_plan(
        db, request_info(request), auth, client_id, plan_id, changes, body.reason.strip()
    )
    return ok(data, "Plan saved.")


@router.delete(
    "/clients/{client_id}/allocation-plans/{plan_id}", response_model=Envelope[None], **OUT
)
async def archive_allocation_plan(
    client_id: uuid.UUID, plan_id: uuid.UUID, body: ReasonBody, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    await plans.archive_plan(
        db, request_info(request), auth, client_id, plan_id, body.reason.strip()
    )
    return ok(None, "Plan archived.")
