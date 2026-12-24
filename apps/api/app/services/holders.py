"""Holders: the legal owners inside a client (PLAN.md M2, §9.3 Holders sheet, §17.2, §22.4).

Every read leaves out soft-deleted holders and holders of deleted clients. Every change is
audited in the same transaction and moves the holder's data_version on (If-Match, §17.1).

The PAN is never written to the audit log, a log line or a response: only its last four
characters. The full PAN comes back only from the Admin reveal, which is itself audited.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security.crypto import CryptoError
from app.core.security.pan import PanGuard, mask, normalise_pan, pan_matches_type
from app.models.account import Account
from app.models.client import Client
from app.models.holder import HOLDER_CODE_PATTERN, Holder
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import IST, _constraint, _lock_user
from app.services.notices import PAN_REVEALED, queue_admin_notice

logger = logging.getLogger("intelbook.holders")

EDITABLE = (
    "name", "holder_type", "relation", "pan", "date_of_birth", "tax_status", "kyc_status",
    "notes",
)  # fmt: skip
REQUIRED = frozenset({"name", "holder_type"})
API_FIELD = {
    "holder_code": "holderCode", "name": "name", "holder_type": "holderType", "pan": "pan",
    "date_of_birth": "dateOfBirth",
}  # fmt: skip
CODE_CONSTRAINT = "uq_ib_holders_client_id_holder_code"
# One live holder per PAN within a client, enforced by the database too (concurrent saves).
PAN_CONSTRAINT = "uq_ib_holders_client_id_pan_hash_live"
TYPE_NAMES = {
    "individual": "Individual", "huf": "HUF", "company": "Company", "trust": "Trust",
    "llp": "LLP", "partnership": "Partnership",
}  # fmt: skip


@dataclass(frozen=True)
class HolderRow:
    holder: Holder
    client: Client


@dataclass
class Saved:
    row: HolderRow
    warnings: list[dict[str, str]] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(UTC)


def _invalid(message: str, name: str, code: str = "INVALID") -> AppError:
    return AppError(400, message, [{"code": code, "field": API_FIELD.get(name, name)}])


def normalise_code(code: str) -> str:
    value = code.strip().upper()
    if not re.match(HOLDER_CODE_PATTERN, value):
        raise _invalid(
            "Holder Code must be 2 to 12 letters, digits or hyphens, e.g. SHAH or SH-HUF.",
            "holder_code",
        )
    return value


def parse_pan(value: str) -> str:
    pan = normalise_pan(value)
    if pan is None:
        raise _invalid("PAN must be 5 letters, 4 digits and a letter, e.g. ABCDE1234F.", "pan")
    return pan


def check_date_of_birth(value: date | None) -> None:
    if value is not None and value > datetime.now(IST).date():
        raise _invalid("The date of birth cannot be in the future.", "date_of_birth")


def holder_summary(holder: Holder) -> dict[str, Any]:
    """The audited view of a holder: never the PAN, only its masked form (XXXXXX234F)."""
    return {
        "holder_code": holder.holder_code,
        "name": holder.name,
        "holder_type": holder.holder_type,
        "relation": holder.relation,
        # Masked as on screen. Not named "pan...": the audit log blanks keys that look like one.
        "tax_id_masked": mask(holder.pan_last_four),
        "date_of_birth": holder.date_of_birth,
        "tax_status": holder.tax_status,
        "kyc_status": holder.kyc_status,
        "notes": holder.notes,
        "data_version": holder.data_version,
    }


def _event(
    ctx: RequestInfo,
    auth: AuthContext,
    event_type: str,
    holder: Holder,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        entity_type="holder",
        entity_id=holder.id,
        client_id=holder.client_id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        before_state=before,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def _type_warning(pan: str, holder_type: str) -> list[dict[str, str]]:
    """W-121: the PAN's 4th character does not match the holder type."""
    if pan_matches_type(pan, holder_type):
        return []
    return [
        {
            "code": "W-121",
            "field": "pan",
            "detail": f"The PAN's type does not match Holder Type {TYPE_NAMES[holder_type]}.",
        }
    ]


async def _live_client(
    db: AsyncSession,
    client_id: uuid.UUID,
    *,
    lock: bool = False,
    missing: str = "Client not found.",
) -> Client:
    query = select(Client).where(Client.id == client_id, Client.is_deleted.is_(False))
    if lock:
        # Key share: a client soft delete (FOR UPDATE) waits until this change commits.
        query = query.with_for_update(key_share=True)
    client = (
        await db.execute(query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if client is None:
        raise AppError(404, missing)
    return client


async def list_holders(db: AsyncSession, client_id: uuid.UUID) -> list[HolderRow]:
    client = await _live_client(db, client_id)
    rows = await db.execute(
        select(Holder)
        .where(Holder.client_id == client_id, Holder.is_deleted.is_(False))
        .order_by(Holder.holder_code)
        .execution_options(populate_existing=True)
    )
    return [HolderRow(h, client) for h in rows.scalars()]


async def get_holder(db: AsyncSession, holder_id: uuid.UUID) -> HolderRow:
    row = (
        await db.execute(
            select(Holder, Client)
            .join(Client, Client.id == Holder.client_id)
            .where(
                Holder.id == holder_id,
                Holder.is_deleted.is_(False),
                Client.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise AppError(404, "Holder not found.")
    return HolderRow(row[0], row[1])


async def _same_pan(
    db: AsyncSession, digest: bytes, client_id: uuid.UUID, exclude: uuid.UUID | None
) -> list[dict[str, str]]:
    """The same PAN on another live holder: refused within the client, a warning across."""
    query = (
        select(Holder.holder_code, Client.client_code, Client.id)
        .join(Client, Client.id == Holder.client_id)
        .where(
            Holder.pan_hash == digest,
            Holder.is_deleted.is_(False),
            Client.is_deleted.is_(False),
        )
    )
    if exclude is not None:
        query = query.where(Holder.id != exclude)
    found = (await db.execute(query)).all()
    for holder_code, _, owner in found:
        if owner == client_id:
            raise _duplicate_pan(holder_code)
    codes = sorted({client_code for _, client_code, _ in found})
    if not codes:
        return []
    return [
        {
            "code": "PAN_ELSEWHERE",
            "field": "pan",
            "detail": f"The same PAN is recorded under client {', '.join(codes)}.",
        }
    ]


def _duplicate_pan(holder_code: str | None = None) -> AppError:
    # Logged with ids only: repeated refusals by one user may be someone guessing a PAN.
    logger.warning("Duplicate PAN refused")
    where = f"holder {holder_code}" if holder_code else "another holder"
    return AppError(
        409,
        f"This PAN is already recorded for {where} of this client.",
        [{"code": "DUPLICATE", "field": "pan"}],
    )


def _save_error(exc: IntegrityError, code: str) -> AppError | None:
    name = _constraint(exc)
    if name == CODE_CONSTRAINT:
        return _duplicate_code(code)
    if name == PAN_CONSTRAINT:
        return _duplicate_pan()
    return None


async def _code_taken(db: AsyncSession, client_id: uuid.UUID, code: str) -> bool:
    found = await db.execute(
        select(Holder.id).where(Holder.client_id == client_id, Holder.holder_code == code)
    )
    return found.first() is not None


def _duplicate_code(code: str) -> AppError:
    return AppError(
        409,
        f"Holder Code {code} is already in use in this client (or by a deleted holder).",
        [{"code": "DUPLICATE", "field": "holderCode"}],
    )


async def create_holder(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    pans: PanGuard,
    client_id: uuid.UUID,
    *,
    holder_code: str,
    name: str,
    holder_type: str,
    relation: str | None,
    pan: str | None,
    date_of_birth: date | None,
    tax_status: str | None,
    kyc_status: str | None,
    notes: str | None,
    commit: bool = True,
) -> Saved:
    code = normalise_code(holder_code)
    if not name:
        raise _invalid("This field is required.", "name", "REQUIRED")
    pan_value = parse_pan(pan) if pan else None
    check_date_of_birth(date_of_birth)
    # The editor (created_by) before the client row, the order ib_delete_user locks them in.
    await _lock_user(db, auth.user.id)
    await _live_client(db, client_id, lock=True)
    # The code first: a taken code must not go on to say whether a PAN is on record.
    if await _code_taken(db, client_id, code):
        raise _duplicate_code(code)
    warnings: list[dict[str, str]] = []
    holder = Holder(
        id=uuid.uuid4(),  # known before the insert: the PAN is encrypted bound to it
        client_id=client_id,
        holder_code=code,
        name=name,
        holder_type=holder_type,
        relation=relation,
        date_of_birth=date_of_birth,
        tax_status=tax_status,
        kyc_status=kyc_status,
        notes=notes,
        data_version=0,
        is_deleted=False,
        created_by=auth.user.id,
    )
    if pan_value:
        sealed = pans.seal(pan_value, holder.id)
        warnings += await _same_pan(db, sealed.digest, client_id, None)
        warnings += _type_warning(pan_value, holder_type)
        holder.pan_encrypted, holder.pan_last_four, holder.pan_hash = (
            sealed.encrypted, sealed.last_four, sealed.digest,
        )  # fmt: skip
    db.add(holder)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        error = _save_error(exc, code)
        if error is not None:
            raise error from exc
        raise
    await db.refresh(holder)
    await write_audit(db, _event(ctx, auth, "CREATE", holder, after=holder_summary(holder)))
    if commit:
        await db.commit()
    return Saved(await get_holder(db, holder.id), warnings)


async def _load_for_change(db: AsyncSession, holder_id: uuid.UUID) -> Holder:
    holder = (
        await db.execute(
            select(Holder)
            .where(Holder.id == holder_id, Holder.is_deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if holder is None:
        raise AppError(404, "Holder not found.")
    return holder


def _check_version(holder: Holder, expected: int | None) -> None:
    if expected is not None and expected != holder.data_version:
        raise AppError(
            409,
            "This holder was changed by someone else. Reload and try again.",
            [{"code": "VERSION_CONFLICT", "detail": f"current version {holder.data_version}"}],
        )


async def _holder_client(db: AsyncSession, holder_id: uuid.UUID) -> uuid.UUID:
    client_id = (
        await db.execute(select(Holder.client_id).where(Holder.id == holder_id))
    ).scalar_one_or_none()
    if client_id is None:
        raise AppError(404, "Holder not found.")
    return client_id


async def update_holder(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    pans: PanGuard,
    holder_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    expected_version: int | None,
    commit: bool = True,
) -> Saved:
    """`changes` holds only the fields sent; a nullable field sent as null is cleared, and
    `pan` sent as null removes the PAN."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise AppError(400, f"These fields cannot be changed: {', '.join(sorted(unknown))}.")
    for name in REQUIRED & set(changes):
        if changes[name] is None:
            raise _invalid("This field is required.", name, "REQUIRED")
    if "date_of_birth" in changes:
        check_date_of_birth(changes["date_of_birth"])
    pan_sent = "pan" in changes
    raw_pan = changes.pop("pan", None)
    new_pan = parse_pan(raw_pan) if raw_pan else None

    await _lock_user(db, auth.user.id)
    await _live_client(db, await _holder_client(db, holder_id), lock=True,
                       missing="Holder not found.")  # fmt: skip
    holder = await _load_for_change(db, holder_id)
    _check_version(holder, expected_version)
    before = holder_summary(holder)
    warnings: list[dict[str, str]] = []

    changed = {k: v for k, v in changes.items() if getattr(holder, k) != v}
    pan_changed = False
    if pan_sent and new_pan is None and holder.pan_encrypted is not None:
        holder.pan_encrypted = holder.pan_last_four = holder.pan_hash = None
        pan_changed = True
    elif new_pan is not None and holder.pan_hash != pans.digest(new_pan):
        sealed = pans.seal(new_pan, holder.id)
        warnings += await _same_pan(db, sealed.digest, holder.client_id, holder.id)
        holder.pan_encrypted, holder.pan_last_four, holder.pan_hash = (
            sealed.encrypted, sealed.last_four, sealed.digest,
        )  # fmt: skip
        pan_changed = True

    if changed or pan_changed:
        now = _now()
        for key, value in changed.items():
            setattr(holder, key, value)
        holder.data_version += 1
        holder.updated_at = now
        holder.updated_by = auth.user.id
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            error = _save_error(exc, holder.holder_code)
            if error is not None:
                raise error from exc
            raise
        await write_audit(
            db, _event(ctx, auth, "UPDATE", holder, before=before, after=holder_summary(holder))
        )
        if holder.pan_encrypted is not None and (pan_changed or "holder_type" in changed):
            current = new_pan or _try_open(pans, holder)
            if current:
                warnings += _type_warning(current, holder.holder_type)
    if commit:
        await db.commit()
    return Saved(await get_holder(db, holder_id), warnings)


async def delete_holder(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    holder_id: uuid.UUID,
    *,
    reason: str,
    expected_version: int | None,
    commit: bool = True,
) -> None:
    """Soft delete with a reason (Admin). The row, its encrypted PAN and its Holder Code stay,
    so the Admin restore screen (§22.5) can bring it back."""
    await _lock_user(db, auth.user.id)
    await _live_client(db, await _holder_client(db, holder_id), lock=True,
                       missing="Holder not found.")  # fmt: skip
    holder = await _load_for_change(db, holder_id)
    _check_version(holder, expected_version)
    # An account saved at the same moment holds a key share on this holder, so it is counted.
    accounts = await db.scalar(
        select(func.count())
        .select_from(Account)
        .where(Account.holder_id == holder_id, Account.is_deleted.is_(False))
    )
    if accounts:
        raise AppError(
            409,
            f"This holder still has {accounts} account{'s' if accounts != 1 else ''}. "
            "Delete or move them first.",
            [{"code": "HAS_ACCOUNTS"}],
        )
    before = holder_summary(holder)
    holder.is_deleted = True
    holder.deleted_at = _now()
    holder.deleted_by = auth.user.id
    holder.deleted_reason = reason
    holder.data_version += 1
    await db.flush()
    await write_audit(
        db,
        _event(ctx, auth, "DELETE", holder, before=before, after=holder_summary(holder),
               reason=reason),
    )  # fmt: skip
    if commit:
        await db.commit()


async def reveal_pan(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, pans: PanGuard, holder_id: uuid.UUID
) -> str:
    """The full PAN, for an Admin; every reveal is audited (PAN_REVEAL) and logged."""
    row = await get_holder(db, holder_id)
    holder = row.holder
    if holder.pan_encrypted is None:
        raise AppError(404, "No PAN is recorded for this holder.")
    try:
        pan = pans.open(holder.pan_encrypted, holder.id)
    except CryptoError as exc:
        logger.error("Stored PAN could not be decrypted", extra={"holder_id": str(holder.id)})
        raise AppError(
            500, "The stored PAN could not be read. Enter it again or contact the IntelBook team."
        ) from exc
    # Every Admin is told by email (§22.4, §23.3); ids only, never the PAN.
    await queue_admin_notice(
        db, PAN_REVEALED, {"by": str(auth.user.id), "holder_id": str(holder.id)}
    )
    await write_audit(db, _event(ctx, auth, "PAN_REVEAL", holder))
    await db.commit()
    logger.warning(
        "PAN revealed", extra={"holder_id": str(holder.id), "user_id": str(auth.user.id)}
    )
    return pan


def _try_open(pans: PanGuard, holder: Holder) -> str | None:
    """The stored PAN, or None if it cannot be decrypted (then no type warning)."""
    if holder.pan_encrypted is None:
        return None
    try:
        return pans.open(holder.pan_encrypted, holder.id)
    except CryptoError:
        logger.error("Stored PAN could not be decrypted", extra={"holder_id": str(holder.id)})
        return None


def holder_view(row: HolderRow) -> dict[str, Any]:
    h = row.holder
    return {
        "id": str(h.id),
        "clientId": str(h.client_id),
        "clientCode": row.client.client_code,
        "holderCode": h.holder_code,
        "name": h.name,
        "holderType": h.holder_type,
        "relation": h.relation,
        "panMasked": mask(h.pan_last_four),
        "dateOfBirth": h.date_of_birth.isoformat() if h.date_of_birth else None,
        "taxStatus": h.tax_status,
        "kycStatus": h.kyc_status,
        "notes": h.notes,
        "dataVersion": h.data_version,
        "createdAt": h.created_at.isoformat(),
        "updatedAt": h.updated_at.isoformat() if h.updated_at else None,
    }
