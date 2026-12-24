"""Audit log writer and verifier with a SHA-256 hash chain (PLAN.md §22.6, §23.2).

row_hash = SHA-256(prev_hash || canonical JSON of the row); the first row has no prev_hash.

Canonical JSON: the hashed fields below (not `id`), keys sorted, no spaces, UTF-8.
Values are normalised so they hash the same after a round trip through PostgreSQL:
UUID -> str, datetime -> ISO 8601 in UTC with microseconds, IP -> compressed address,
Decimal -> str, a float with no fraction -> int, NaN/Infinity and NUL characters rejected.

Writers are serialised with a transaction-level advisory lock, so ids follow chain order.
The audit row is written in the caller's transaction and commits with the change it records.
Requires READ COMMITTED (the PostgreSQL default), so each writer sees the previous head.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import redact, redact_text
from app.models.audit import AuditLog

HASH_VERSION = 1
# pg_advisory_xact_lock key for the audit chain ("ibaudit" in ASCII).
CHAIN_LOCK_KEY = 0x69_62_61_75_64_69_74

EVENT_TYPES = frozenset(
    {
        # Auth and users
        "LOGIN", "LOGIN_FAIL", "LOGIN_LOCKED", "MFA_FAIL", "LOGOUT", "SESSION_EXPIRED",
        "SESSION_REVOKED", "USER_INVITE", "USER_ROLE_CHANGE", "USER_DEACTIVATE",
        "USER_REACTIVATE", "USER_DELETE", "PASSWORD_RESET_SENT", "PASSWORD_SET", "MFA_ENROLLED",
        "MFA_RESET",
        # Data
        "CREATE", "UPDATE", "DELETE", "RESTORE", "SNAPSHOT_EDIT", "SNAPSHOT_RESTORE",
        "FEE_CHANGE", "INSTRUMENT_VERIFY", "INSTRUMENT_MERGE", "INSTRUMENT_SEED_LOAD", "ALIAS_ADD",
        # Uploads
        "UPLOAD_SUBMITTED", "UPLOAD_PROCESSED", "UPLOAD_FAILED", "WARNING_ACKNOWLEDGED",
        "MATCH_DECIDED", "STALE_OVERRIDE", "UPLOAD_COMMITTED", "UPLOAD_DISCARDED",
        "UPLOAD_EXPIRED", "UPLOAD_NEW_CLIENT",
        # Exports
        "TEMPLATE_EXPORT", "REPORT_GENERATED", "REPORT_DOWNLOADED", "AUDIT_EXPORT",
        "UPLOAD_FILE_DOWNLOADED",
        # Sensitive
        "PAN_REVEAL", "SETTINGS_CHANGE", "TEMPLATE_VERSION_CHANGE",
        # System
        "MARKET_DATA_RUN", "RECOMPUTE_DONE", "AUDIT_CHAIN_VERIFIED",
    }
)  # fmt: skip

HASHED_FIELDS = (
    "event_time", "user_id", "event_type", "entity_type", "entity_id", "client_id",
    "batch_id", "before_state", "after_state", "reason", "ip_address", "user_agent",
    "request_id", "session_id",
)  # fmt: skip


class AuditError(ValueError):
    pass


# --- Normalisation and hashing ---------------------------------------------------------


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise AuditError(f"Audit text fields must be strings, not {type(value).__name__}")
    if "\x00" in value:
        raise AuditError("Audit values cannot contain NUL characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AuditError("Audit values must be valid Unicode text") from exc
    return value


def normalize_json(value: Any) -> Any:
    """Return a JSON value that survives a JSONB round trip unchanged."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AuditError("Audit values cannot be NaN or Infinity")
        return int(value) if value.is_integer() else value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise AuditError("Audit values cannot be NaN or Infinity")
        return str(value)
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return _timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {_text(str(k)): normalize_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [normalize_json(v) for v in value]
    raise AuditError(f"Audit values cannot hold {type(value).__name__}")


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise AuditError("Audit timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _uuid(value: uuid.UUID | str | None) -> str | None:
    return None if value is None else str(uuid.UUID(str(value)))


def _ip(value: object | None) -> str | None:
    if value is None:
        return None
    raw = str(value)
    # A stored INET can come back with a host prefix (/32 or /128).
    host, _, prefix = raw.partition("/")
    try:
        address = ipaddress.ip_address(host)
        single_host = not prefix or int(prefix) == address.max_prefixlen
    except ValueError as exc:
        raise AuditError("Audit IP address is not valid") from exc
    if not single_host:
        raise AuditError("Audit IP addresses must be single hosts")
    return address.compressed


def canonical_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    """The hashed view of a row, from either an event about to be written or a stored row."""
    event_time = row["event_time"]
    return {
        "v": HASH_VERSION,
        "event_time": _timestamp(event_time) if isinstance(event_time, datetime) else event_time,
        "user_id": _uuid(row.get("user_id")),
        "event_type": _text(row["event_type"]),
        "entity_type": _text(row["entity_type"]),
        "entity_id": _uuid(row.get("entity_id")),
        "client_id": _uuid(row.get("client_id")),
        "batch_id": _uuid(row.get("batch_id")),
        "before_state": normalize_json(row.get("before_state")),
        "after_state": normalize_json(row.get("after_state")),
        "reason": None if row.get("reason") is None else _text(row["reason"]),
        "ip_address": _ip(row.get("ip_address")),
        "user_agent": None if row.get("user_agent") is None else _text(row["user_agent"]),
        "request_id": None if row.get("request_id") is None else _text(row["request_id"]),
        "session_id": _uuid(row.get("session_id")),
    }


def canonical_json(row: Mapping[str, Any]) -> bytes:
    return json.dumps(
        canonical_payload(row), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def compute_row_hash(prev_hash: bytes | None, row: Mapping[str, Any]) -> bytes:
    return hashlib.sha256((prev_hash or b"") + canonical_json(row)).digest()


# --- Writer ------------------------------------------------------------------------------


@dataclass(frozen=True)
class AuditEvent:
    event_type: str
    entity_type: str
    user_id: uuid.UUID | None = None
    entity_id: uuid.UUID | None = None
    client_id: uuid.UUID | None = None
    batch_id: uuid.UUID | None = None
    before_state: Mapping[str, Any] | None = None
    after_state: Mapping[str, Any] | None = None
    reason: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class WrittenAudit:
    id: int
    row_hash: bytes


def _state(value: Mapping[str, Any] | None) -> Any:
    # Secrets (password hashes, tokens, MFA secrets, PAN) never enter the audit log.
    # Normalise first so every nested mapping is a plain dict that redact() walks.
    return None if value is None else redact(normalize_json(value))


def _checked_row(event: AuditEvent) -> dict[str, Any]:
    if event.event_type not in EVENT_TYPES:
        raise AuditError(f"Unknown audit event type: {event.event_type}")
    if not event.entity_type:
        raise AuditError("Audit entity_type is required")

    row: dict[str, Any] = {
        "event_time": datetime.now(UTC),  # placeholder, replaced once the lock is held
        "user_id": event.user_id,
        "event_type": event.event_type,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "client_id": event.client_id,
        "batch_id": event.batch_id,
        "before_state": _state(event.before_state),
        "after_state": _state(event.after_state),
        "reason": None if event.reason is None else redact_text(_text(event.reason)),
        "ip_address": _ip(event.ip_address),
        "user_agent": event.user_agent,
        "request_id": event.request_id,
        "session_id": event.session_id,
    }
    canonical_payload(row)  # reject bad input before taking the lock
    return row


async def _chain_head(session: AsyncSession) -> bytes | None:
    """Take the chain lock and read the last hash. Two statements on purpose: one statement
    would read the head as it was before the lock was granted."""
    isolation = (
        await session.execute(
            text("SELECT current_setting('transaction_isolation'), pg_advisory_xact_lock(:key)"),
            {"key": CHAIN_LOCK_KEY},
        )
    ).scalar_one()
    if isolation != "read committed":
        # Under a snapshot isolation level the head read below could be stale (a fork).
        raise AuditError(f"Audit writes need READ COMMITTED, not {isolation}")
    return (
        await session.execute(select(AuditLog.row_hash).order_by(AuditLog.id.desc()).limit(1))
    ).scalar_one_or_none()


async def write_audits(session: AsyncSession, events: Sequence[AuditEvent]) -> None:
    """Append many events, in this order, with a few statements in all. As for write_audit():
    the last thing before the commit."""
    rows = [_checked_row(event) for event in events]
    if not rows:
        return
    head = await _chain_head(session)
    for row in rows:
        row["event_time"] = datetime.now(UTC)
        row["prev_hash"], row["row_hash"] = head, compute_row_hash(head, row)
        head = row["row_hash"]
    # Sent as one batch of single-row inserts, run in order, so the ids follow the chain.
    await session.execute(insert(AuditLog.__table__), rows)  # type: ignore[arg-type]


async def write_audit(session: AsyncSession, event: AuditEvent) -> WrittenAudit:
    """Append one event to the chain inside the caller's transaction (not committed here).

    The chain lock is held until that transaction ends, so every audited transaction is
    serialised from this call to its commit. Make this the last statement before commit:
    no slow work, external calls or further row locks after it.
    """
    row = _checked_row(event)
    prev_hash = await _chain_head(session)
    row["event_time"] = datetime.now(UTC)  # after the lock, so time order follows id order
    row_hash = compute_row_hash(prev_hash, row)
    new_id = (
        await session.execute(
            insert(AuditLog)
            .values(**row, prev_hash=prev_hash, row_hash=row_hash)
            .returning(AuditLog.id)
        )
    ).scalar_one()
    return WrittenAudit(id=new_id, row_hash=row_hash)


# --- Verifier ----------------------------------------------------------------------------


@dataclass
class ChainReport:
    ok: bool = True
    rows_checked: int = 0
    head_id: int | None = None
    head_hash: bytes | None = None
    broken_at_id: int | None = None
    problem: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rows_checked": self.rows_checked,
            "head_id": self.head_id,
            "head_hash": self.head_hash.hex() if self.head_hash else None,
            "broken_at_id": self.broken_at_id,
            "problem": self.problem,
        }


class ChainVerifier:
    """Checks rows one at a time, in id order, and stops at the first break."""

    def __init__(self) -> None:
        self.report = ChainReport()

    def feed(self, row: Mapping[str, Any]) -> bool:
        """Check one row. Returns False once the chain is broken."""
        report = self.report
        if not report.ok:
            return False
        row_id = int(row["id"])
        prev_hash = None if row["prev_hash"] is None else bytes(row["prev_hash"])
        if report.head_id is not None and row_id <= report.head_id:
            return self._broken(row_id, "rows are out of order")
        if prev_hash != report.head_hash:
            return self._broken(row_id, "prev_hash does not match the previous row")
        try:
            recomputed = compute_row_hash(prev_hash, row)
        except (AuditError, ValueError) as exc:
            return self._broken(row_id, f"row cannot be hashed: {exc}")
        if recomputed != bytes(row["row_hash"]):
            return self._broken(row_id, "row_hash does not match the row's content")
        report.rows_checked += 1
        report.head_id = row_id
        report.head_hash = recomputed
        return True

    def _broken(self, row_id: int, problem: str) -> bool:
        self.report.ok = False
        self.report.broken_at_id = row_id
        self.report.problem = problem
        return False


def verify_rows(rows: Iterable[Mapping[str, Any]]) -> ChainReport:
    verifier = ChainVerifier()
    for row in rows:
        if not verifier.feed(row):
            break
    return verifier.report


async def _stored_rows(session: AsyncSession, batch_size: int) -> AsyncIterator[dict[str, Any]]:
    columns = [AuditLog.id, AuditLog.prev_hash, AuditLog.row_hash] + [
        getattr(AuditLog, name) for name in HASHED_FIELDS
    ]
    after = 0
    while True:
        result = await session.execute(
            select(*columns).where(AuditLog.id > after).order_by(AuditLog.id).limit(batch_size)
        )
        batch = [dict(r._mapping) for r in result]
        if not batch:
            return
        for row in batch:
            yield row
        after = batch[-1]["id"]


async def verify_chain(session: AsyncSession, batch_size: int = 1000) -> ChainReport:
    """Verify the whole stored chain, streaming it in batches of `batch_size` rows."""
    verifier = ChainVerifier()
    async for row in _stored_rows(session, batch_size):
        if not verifier.feed(row):
            break
    return verifier.report


async def record_verification(session: AsyncSession, report: ChainReport) -> WrittenAudit:
    """Append AUDIT_CHAIN_VERIFIED with the verified head, anchoring it for the next run."""
    return await write_audit(
        session,
        AuditEvent(
            event_type="AUDIT_CHAIN_VERIFIED",
            entity_type="audit_log",
            after_state=report.summary(),
        ),
    )
