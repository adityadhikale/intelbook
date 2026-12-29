"""Clients and their business lines: list, create, update and soft delete (PLAN.md v1.6 M2,
§16, §17.2, §22.5).

Every read leaves out soft-deleted rows. Every change is audited in the same transaction
(CREATE, UPDATE, DELETE with before and after state and the client id) and moves the client's
data_version on, so a stale edit or template is refused with 409 (§17.1 If-Match).

A client is in one or more business lines (RIA, PMS, Outer PMS) with one category in each.
The lines are part of the client's audited state; a line taken away is soft-deleted.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Integer, Select, cast, exists, func, literal, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.client import LINE_CATEGORIES, Client, ClientBusinessLine
from app.models.market import Benchmark
from app.models.user import User
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.daily_values import queue_client

# pg_advisory_xact_lock key that serialises picking the next free Client ID ("ibclient").
CLIENT_CODE_LOCK = 0x6962636C69656E74
CODE_PREFIX = "CCL-"
CODE_DIGITS = 6
CLIENT_CODE_MAX = 10**CODE_DIGITS - 1
_CODE = re.compile(rf"^{CODE_PREFIX}[0-9]{{{CODE_DIGITS}}}$")
LINE_ORDER = tuple(LINE_CATEGORIES)  # ria, pms, outer_pms

# Fields a portal edit may change (the Client ID never changes once given).
EDITABLE = (
    "name", "client_type", "status", "onboarding_date", "relationship_manager_id",
    "risk_profile", "default_benchmark_id", "notes", "business_lines",
)  # fmt: skip
REQUIRED = frozenset({"name", "client_type", "status", "business_lines"})

SORTS = {
    "client_code": Client.client_code,
    "name": Client.name,
    "status": Client.status,
    "updated_at": func.coalesce(Client.updated_at, Client.created_at),
}

Lines = dict[str, str | None]  # business line -> category (None for Outer PMS)

# India Standard Time has no daylight saving, so a fixed offset is exact (§15: dates in IST).
IST = timezone(timedelta(hours=5, minutes=30))
# Field names in error responses, as the web app sends them.
API_FIELD = {
    "name": "name", "client_type": "clientType", "status": "status",
    "business_lines": "businessLines", "onboarding_date": "onboardingDate",
}  # fmt: skip
CODE_CONSTRAINT = "uq_ib_clients_client_code"


@dataclass(frozen=True)
class ClientRow:
    client: Client
    manager: User | None
    lines: list[ClientBusinessLine] = field(default_factory=list)


@dataclass(frozen=True)
class ClientPage:
    rows: list[ClientRow]
    total: int


def _now() -> datetime:
    return datetime.now(UTC)


def normalise_code(code: str) -> str:
    value = code.strip().upper()
    if not _CODE.match(value):
        raise AppError(
            400,
            "Client ID must be CCL- followed by 6 digits, e.g. CCL-000012.",
            [{"code": "INVALID", "field": "clientCode"}],
        )
    return value


def validate_lines(pairs: Iterable[tuple[str, str | None]]) -> Lines:
    """One entry per line; RIA Individual / Non-Individual, PMS also NRI, Outer PMS none."""
    lines: Lines = {}
    for line, category in pairs:
        if line not in LINE_CATEGORIES:
            raise _line_error(f"Unknown business line '{line}'.")
        if line in lines:
            raise _line_error("Each business line can be given only once.")
        allowed = LINE_CATEGORIES[line]
        if allowed and category not in allowed:
            raise _line_error(f"Choose the client's {_LINE_NAMES[line]} category.")
        if not allowed and category is not None:
            raise _line_error("Outer PMS has no category.")
        lines[line] = category
    return lines


_LINE_NAMES = {"ria": "RIA", "pms": "PMS", "outer_pms": "Outer PMS"}


def _line_error(message: str) -> AppError:
    return AppError(400, message, [{"code": "INVALID", "field": "businessLines"}])


def _lines_state(lines: Iterable[ClientBusinessLine]) -> dict[str, str | None]:
    return {row.business_line: row.category for row in lines}


def client_summary(client: Client, lines: Mapping[str, str | None]) -> dict[str, Any]:
    """The audited view of a client (before and after state)."""
    return {
        "client_code": client.client_code,
        "name": client.name,
        "client_type": client.client_type,
        "status": client.status,
        "onboarding_date": client.onboarding_date,
        "relationship_manager_id": client.relationship_manager_id,
        "risk_profile": client.risk_profile,
        "default_benchmark_id": client.default_benchmark_id,
        "notes": client.notes,
        "business_lines": {k: lines[k] for k in LINE_ORDER if k in lines},
        "data_version": client.data_version,
    }


def _event(
    ctx: RequestInfo,
    auth: AuthContext,
    event_type: str,
    client: Client,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        entity_type="client",
        entity_id=client.id,
        client_id=client.id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        before_state=before,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def parse_sort(sort: str | None) -> list[Any]:
    """`?sort=name,-updated_at` (§17.1). Unknown fields are a 400, not silently ignored."""
    order: list[Any] = []
    for part in (sort or "client_code").split(","):
        part = part.strip()
        descending = part.startswith("-")
        key = part.lstrip("-")
        column = SORTS.get(key)
        if column is None:
            raise AppError(
                400,
                f"Cannot sort by '{key}'. Use one of: {', '.join(SORTS)}.",
                [{"code": "INVALID", "field": "sort"}],
            )
        order.append(column.desc() if descending else column.asc())
    order.append(Client.id.asc())  # a stable order across pages
    return order


def _live() -> Select[Client, User]:
    return (
        select(Client, User)
        .outerjoin(User, User.id == Client.relationship_manager_id)
        .where(Client.is_deleted.is_(False))
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _live_lines(
    db: AsyncSession, client_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[ClientBusinessLine]]:
    found: dict[uuid.UUID, list[ClientBusinessLine]] = {cid: [] for cid in client_ids}
    if not client_ids:
        return found
    rows = await db.execute(
        select(ClientBusinessLine)
        .where(
            ClientBusinessLine.client_id.in_(client_ids),
            ClientBusinessLine.is_deleted.is_(False),
        )
        .execution_options(populate_existing=True)
    )
    for line in rows.scalars():
        found[line.client_id].append(line)
    for lines in found.values():
        lines.sort(key=lambda row: LINE_ORDER.index(row.business_line))
    return found


async def list_clients(
    db: AsyncSession,
    *,
    q: str | None,
    status: str | None,
    business_line: str | None,
    rm_id: uuid.UUID | None,
    page: int,
    page_size: int,
    sort: str | None,
) -> ClientPage:
    query = _live()
    if q and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        query = query.where(
            or_(
                Client.name.ilike(pattern, escape="\\"),
                Client.client_code.ilike(pattern, escape="\\"),
            )
        )
    if status:
        query = query.where(Client.status == status)
    if business_line:
        query = query.where(
            exists().where(
                ClientBusinessLine.client_id == Client.id,
                ClientBusinessLine.business_line == business_line,
                ClientBusinessLine.is_deleted.is_(False),
            )
        )
    if rm_id:
        query = query.where(Client.relationship_manager_id == rm_id)
    total = (
        await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))
    ).scalar_one()
    result = (
        await db.execute(
            query.order_by(*parse_sort(sort)).limit(page_size).offset((page - 1) * page_size)
        )
    ).all()
    lines = await _live_lines(db, [c.id for c, _ in result])
    return ClientPage([ClientRow(c, m, lines[c.id]) for c, m in result], int(total))


async def get_client(db: AsyncSession, client_id: uuid.UUID) -> ClientRow:
    row = (
        await db.execute(
            _live().where(Client.id == client_id).execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise AppError(404, "Client not found.")
    lines = await _live_lines(db, [client_id])
    return ClientRow(row[0], row[1], lines[client_id])


def check_onboarding_date(value: date | None) -> None:
    """Not in the future (India time), as the template's Onboarding Date rule (§9.3)."""
    if value is not None and value > datetime.now(IST).date():
        raise AppError(
            400,
            "The onboarding date cannot be in the future.",
            [{"code": "INVALID", "field": "onboardingDate"}],
        )


async def _lock_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Key-share locked to commit, so a permanent user delete cannot remove the user between
    this check and the write. Taken before any client row lock: ib_delete_user locks the user
    row and then needs key-share on the client rows that point at it."""
    return (
        await db.execute(
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _require_active_manager(user: User | None) -> None:
    if user is None or not user.is_active:
        raise AppError(
            400,
            "The relationship manager must be an active IntelBook user.",
            [{"code": "INVALID", "field": "relationshipManagerId"}],
        )


async def _manager(db: AsyncSession, user_id: uuid.UUID | None) -> None:
    """Checks and locks the relationship manager (an active user)."""
    if user_id is not None:
        _require_active_manager(await _lock_user(db, user_id))


async def relationship_managers(db: AsyncSession) -> list[User]:
    """Active users, who may be a client's relationship manager."""
    result = await db.execute(select(User).where(User.is_active).order_by(User.full_name))
    return list(result.scalars())


async def _next_code(db: AsyncSession) -> str:
    """The lowest number no client has ever had (deleted clients included), so an ID is never
    reused and an ID typed in for an existing client does not move the numbering on."""
    number_part = cast(func.substr(Client.client_code, len(CODE_PREFIX) + 1), Integer)
    used = select(number_part.label("n")).cte("used")
    taken = used.alias("taken")
    candidates = select(literal(0).label("n")).union_all(select(used.c.n)).subquery()
    lowest_gap = select(func.min(candidates.c.n + 1)).where(
        ~exists().where(taken.c.n == candidates.c.n + 1)
    )
    number = int((await db.execute(lowest_gap)).scalar_one())
    if number > CLIENT_CODE_MAX:
        raise AppError(409, "Every Client ID up to CCL-999999 has been given.")
    return f"{CODE_PREFIX}{number:0{CODE_DIGITS}d}"


def _constraint(exc: IntegrityError) -> str | None:
    """The violated constraint's name, from asyncpg's error behind SQLAlchemy's wrapper."""
    cause = getattr(exc.orig, "__cause__", None)
    name = getattr(cause, "constraint_name", None)
    return name if isinstance(name, str) else None


def _duplicate(code: str) -> AppError:
    return AppError(
        409,
        f"Client ID {code} is already in use (or belonged to a deleted client).",
        [{"code": "DUPLICATE", "field": "clientCode"}],
    )


def _new_line(
    client: Client, line: str, category: str | None, auth: AuthContext
) -> ClientBusinessLine:
    return ClientBusinessLine(
        client_id=client.id,
        business_line=line,
        category=category,
        is_deleted=False,
        created_by=auth.user.id,
    )


async def create_client(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    *,
    client_code: str | None,
    name: str,
    client_type: str,
    status: str,
    onboarding_date: date | None,
    relationship_manager_id: uuid.UUID | None,
    risk_profile: str | None,
    notes: str | None,
    business_lines: Lines,
) -> ClientRow:
    if not business_lines:
        raise _line_error("Choose at least one business line.")
    check_onboarding_date(onboarding_date)
    await _manager(db, relationship_manager_id)
    code = normalise_code(client_code) if client_code else None
    # Held to commit, so two clients created at once never pick the same number.
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CLIENT_CODE_LOCK})
    code = code or await _next_code(db)
    client = Client(
        client_code=code,
        name=name,
        client_type=client_type,
        status=status,
        onboarding_date=onboarding_date,
        relationship_manager_id=relationship_manager_id,
        risk_profile=risk_profile,
        notes=notes,
        data_version=0,
        is_deleted=False,
        created_by=auth.user.id,
    )
    db.add(client)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _constraint(exc) == CODE_CONSTRAINT:
            raise _duplicate(code) from exc
        raise
    lines = [_new_line(client, k, v, auth) for k, v in business_lines.items()]
    db.add_all(lines)
    await db.flush()
    await db.refresh(client)
    await write_audit(
        db, _event(ctx, auth, "CREATE", client, after=client_summary(client, business_lines))
    )
    await db.commit()
    return await get_client(db, client.id)


def parse_if_match(value: str | None, record: str = "client") -> int | None:
    """If-Match carries the record's data_version, bare or as an ETag ("3", W/"3")."""
    if value is None or not value.strip():
        return None
    raw = value.strip().removeprefix("W/").strip('"')
    if not re.fullmatch(r"[0-9]{1,9}", raw):
        raise AppError(400, f"If-Match must be the {record}'s data version.", [{"code": "INVALID"}])
    return int(raw)


async def _load_for_change(db: AsyncSession, client_id: uuid.UUID) -> Client:
    client = (
        await db.execute(
            select(Client)
            .where(Client.id == client_id, Client.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if client is None:
        raise AppError(404, "Client not found.")
    return client


def _check_version(client: Client, expected: int | None) -> None:
    if expected is not None and expected != client.data_version:
        raise AppError(
            409,
            "This client was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {client.data_version}"}],
        )


async def check_benchmark(db: AsyncSession, benchmark_id: uuid.UUID | None, field: str) -> None:
    if benchmark_id is None:
        return
    found = await db.execute(
        select(Benchmark.id).where(Benchmark.id == benchmark_id, Benchmark.is_deleted.is_(False))
    )
    if found.first() is None:
        error = [{"code": "INVALID", "field": field}]
        raise AppError(400, "Choose a benchmark from the list.", error)


def _retire(line: ClientBusinessLine, auth: AuthContext, now: datetime, reason: str) -> None:
    line.is_deleted = True
    line.deleted_at = now
    line.deleted_by = auth.user.id
    line.deleted_reason = reason


def _apply_lines(
    client: Client,
    current: list[ClientBusinessLine],
    wanted: Lines,
    auth: AuthContext,
    now: datetime,
) -> list[ClientBusinessLine]:
    """Soft-delete lines taken away, change categories, add new lines. Returns new rows."""
    by_line = {row.business_line: row for row in current}
    for line, row in by_line.items():
        if line not in wanted:
            _retire(row, auth, now, "Business line removed from the client")
        elif row.category != wanted[line]:
            row.category = wanted[line]
            row.updated_at = now
            row.updated_by = auth.user.id
    return [_new_line(client, k, v, auth) for k, v in wanted.items() if k not in by_line]


async def update_client(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    client_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    expected_version: int | None,
    commit: bool = True,
) -> ClientRow:
    """`changes` holds only the fields sent; a nullable field sent as null is cleared.
    `business_lines`, when sent, is the client's whole set of lines."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise AppError(400, f"These fields cannot be changed: {', '.join(sorted(unknown))}.")
    for name in REQUIRED & set(changes):
        if changes[name] is None:
            raise AppError(
                400, "This field is required.", [{"code": "REQUIRED", "field": API_FIELD[name]}]
            )
    if "onboarding_date" in changes:
        check_onboarding_date(changes["onboarding_date"])
    if "business_lines" in changes and not changes["business_lines"]:
        raise _line_error("Choose at least one business line.")
    new_manager_id = changes.get("relationship_manager_id")
    # Every user this change points at (the editor as updated_by, the new manager), locked in
    # id order before the client row, the order ib_delete_user takes them in.
    locked = {
        uid: await _lock_user(db, uid)
        for uid in sorted({auth.user.id, *([new_manager_id] if new_manager_id else [])})
    }
    new_manager = locked.get(new_manager_id) if new_manager_id else None
    client = await _load_for_change(db, client_id)
    _check_version(client, expected_version)
    if new_manager_id and new_manager_id != client.relationship_manager_id:
        _require_active_manager(new_manager)
    await check_benchmark(db, changes.get("default_benchmark_id"), "defaultBenchmarkId")
    current_lines = (await _live_lines(db, [client_id]))[client_id]
    before = client_summary(client, _lines_state(current_lines))
    wanted_lines: Lines | None = changes.pop("business_lines", None)
    changed = {k: v for k, v in changes.items() if getattr(client, k) != v}
    lines_changed = wanted_lines is not None and wanted_lines != _lines_state(current_lines)
    if changed or lines_changed:
        now = _now()
        for key, value in changed.items():
            setattr(client, key, value)
        if lines_changed and wanted_lines is not None:
            # Retire and change first, so the partial unique index sees no two live rows.
            added = _apply_lines(client, current_lines, wanted_lines, auth, now)
            await db.flush()
            db.add_all(added)
        client.data_version += 1
        client.updated_at = now
        client.updated_by = auth.user.id
        await db.flush()
        after_lines = (
            wanted_lines if lines_changed and wanted_lines is not None else before["business_lines"]
        )
        await write_audit(
            db,
            _event(ctx, auth, "UPDATE", client, before=before,
                   after=client_summary(client, after_lines)),
        )  # fmt: skip
    if commit:
        await db.commit()
    return await get_client(db, client_id)


async def delete_client(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    client_id: uuid.UUID,
    *,
    reason: str,
    expected_version: int | None,
) -> None:
    """Soft delete with a reason (Admin). The row, its lines and its Client ID stay, so the
    Admin restore screen (Phase 1 week 7, §22.5) can bring the client back whole."""
    client = await _load_for_change(db, client_id)
    _check_version(client, expected_version)
    lines = _lines_state((await _live_lines(db, [client_id]))[client_id])
    before = client_summary(client, lines)
    client.is_deleted = True
    client.deleted_at = _now()
    client.deleted_by = auth.user.id
    client.deleted_reason = reason
    client.data_version += 1
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "DELETE", client, before=before, after=client_summary(client, lines),
               reason=reason),
    )  # fmt: skip
    await queue_client(db, client.id)
    await db.commit()
