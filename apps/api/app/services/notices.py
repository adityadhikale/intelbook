"""Emails to Admins about security events (PLAN.md §22.4, §23.3): a revealed PAN, a broken
audit chain; and about market data that could not be loaded (§13).

queue_admin_notice() adds one `send_email` job per active Admin, in the caller's transaction,
so the notice is sent if and only if the event was saved, and a provider failure is retried
for that Admin alone. A job holds ids and codes only; the text is written when it is sent and
never carries the PAN or the holder's name. A retry can repeat an email, never lose one
quietly: the job ends `failed` with its reason.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.roles import Role
from app.models.client import Client
from app.models.holder import Holder
from app.models.user import User
from app.services import jobs
from app.services.clients import IST
from app.services.email import EmailMessage, EmailSender

logger = logging.getLogger("intelbook.notices")

PAN_REVEALED = "pan_revealed"
AUDIT_BROKEN = "audit_chain_broken"
MARKET_DATA_FAILED = "market_data_failed"


async def queue_admin_notice(db: AsyncSession, notice: str, details: dict[str, Any]) -> int:
    """One email job for each active Admin who has accepted the invitation. No commit here.
    Returns how many were queued."""
    admins = (
        await db.execute(
            select(User.id).where(
                User.role == Role.ADMIN, User.is_active, User.password_hash.is_not(None)
            )
        )
    ).scalars()
    at = datetime.now(UTC).isoformat()
    queued = 0
    for admin_id in admins:
        payload = {"notice": notice, "to": str(admin_id), "at": at, **details}
        await jobs.enqueue(db, "send_email", payload, commit=False)
        queued += 1
    return queued


async def _pan_revealed(db: AsyncSession, payload: dict[str, Any], when: str) -> tuple[str, str]:
    by = await db.get(User, uuid.UUID(payload["by"]))
    codes = (
        await db.execute(
            select(Holder.holder_code, Client.client_code)
            .join(Client, Client.id == Holder.client_id)
            .where(Holder.id == uuid.UUID(payload["holder_id"]))
        )
    ).one_or_none()
    holder, client = codes if codes else ("(not found)", "(not found)")
    who = f"{by.full_name} ({by.email})" if by else "A user who has since been deleted"
    return (
        "IntelBook: a full PAN was shown",
        f"{who} opened the full PAN of a holder.\n\n"
        f"Client: {client}\nHolder Code: {holder}\nTime: {when}\n\n"
        "If this was expected, there is nothing to do. If not, look at Admin -> Audit log "
        "(PAN_REVEAL) and speak to them.",
    )


def _audit_broken(payload: dict[str, Any], when: str) -> tuple[str, str]:
    return (
        "IntelBook: the audit log check failed",
        f"The nightly check found that the audit log no longer matches its own record.\n\n"
        f"First bad entry: {payload['broken_at_id']}\nTime of the check: {when}\n\n"
        "An entry may have been changed or removed outside IntelBook. Contact the IntelBook "
        "team before anything else is changed.",
    )


def _market_data_failed(payload: dict[str, Any], when: str) -> tuple[str, str]:
    return (
        "IntelBook: market data could not be loaded",
        f"Source: {payload['source']}\nDate: {payload['date']}\nTime: {when}\n"
        f"Reason: {payload['reason']}\n\n"
        "Values keep using the last price until it is loaded. See Admin -> Market data.",
    )


async def send_notice(
    factory: async_sessionmaker[AsyncSession], sender: EmailSender, payload: dict[str, Any]
) -> None:
    """The `send_email` job. An Admin deactivated since then gets nothing."""
    when = datetime.fromisoformat(payload["at"]).astimezone(IST).strftime("%d-%b-%Y %H:%M IST")
    async with factory() as db:
        to = await db.get(User, uuid.UUID(payload["to"]))
        if to is None or not to.is_active or to.role != Role.ADMIN:
            return
        name, address = to.full_name, to.email
        if payload["notice"] == PAN_REVEALED:
            subject, body = await _pan_revealed(db, payload, when)
        elif payload["notice"] == AUDIT_BROKEN:
            subject, body = _audit_broken(payload, when)
        elif payload["notice"] == MARKET_DATA_FAILED:
            subject, body = _market_data_failed(payload, when)
        else:
            raise ValueError("Unknown notice")
    # Sent after the session is closed: the provider can take seconds.
    await sender.send(EmailMessage(address, subject, f"Hello {name},\n\n{body}\n\nCREST"))
