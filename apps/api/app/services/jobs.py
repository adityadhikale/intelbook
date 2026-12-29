"""The job queue on ib_jobs (PLAN.md §20.5).

enqueue() adds a job. The worker claims one at a time with FOR UPDATE SKIP LOCKED, so two
workers never take the same job; a failed attempt is retried with backoff, up to three
attempts, then the job is `failed` with its message. A job whose worker died mid-run is
picked up again once its lock is old. Handlers are idempotent: running one twice is safe.

Times come from the database clock (now()), so workers on different machines agree.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.logging import redact_text
from app.models.job import Job

logger = logging.getLogger("intelbook.jobs")

# What a job may be (§20.5). A handler for each joins with the feature that needs it.
JOB_TYPES = (
    "process_upload",
    "recompute_client",
    "performance_totals",
    "generate_report",
    "expire_uploads",
    "send_email",
    "verify_audit",
    "purge_sessions",
    "load_market_data",
)
MAX_ATTEMPTS = 3
# Wait before attempt 2 and attempt 3.
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5))
# A running job whose lock is older than this lost its worker.
STALE_AFTER = timedelta(minutes=15)
MAX_ERROR_CHARS = 1000


@dataclass(frozen=True)
class Claimed:
    id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    attempt: int  # 1 for the first run


def _message(error: BaseException) -> str:
    """What is kept of a failure: its type and text, with secrets and PANs blanked."""
    return redact_text(f"{type(error).__name__}: {error}")[:MAX_ERROR_CHARS]


async def enqueue(
    db: AsyncSession,
    job_type: str,
    payload: dict[str, Any] | None = None,
    *,
    delay: timedelta | None = None,
    allowed: tuple[str, ...] = JOB_TYPES,
    commit: bool = True,
) -> uuid.UUID:
    """Add a job and commit. `delay` holds it back; it is due once the database clock passes
    it. Ids go in the payload, never data (a PAN, a file's contents)."""
    if job_type not in allowed:
        raise AppError(500, f"Unknown job type {job_type}.")
    job = Job(
        id=uuid.uuid4(),
        job_type=job_type,
        payload=payload or {},
        run_after=func.now() + delay if delay else func.now(),
    )
    db.add(job)
    if commit:
        await db.commit()
    return job.id


async def claim_next(db: AsyncSession, worker_id: str) -> Claimed | None:
    """Take the oldest due job and mark it running, or None when nothing is due."""
    row = (
        await db.execute(
            select(Job)
            .where(Job.status == "queued", Job.run_after <= func.now())
            # Recalculations come in dozens after a price load: nobody waits for them. The
            # firm's returns are made from all of them, so they come last.
            .order_by(
                Job.job_type == "performance_totals",
                Job.job_type == "recompute_client",
                Job.run_after,
                Job.created_at,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if row is None:
        await db.rollback()
        return None
    row.status = "running"
    row.attempts += 1
    row.locked_by = worker_id
    row.locked_at = func.now()
    claimed = Claimed(row.id, row.job_type, dict(row.payload), row.attempts)
    await db.commit()
    return claimed


def _mine(job_id: uuid.UUID, me: str, attempt: int) -> tuple[Any, ...]:
    """The job as this worker claimed it: running, locked by it, on the same attempt. A job
    that was recovered and claimed by another worker meanwhile no longer matches, so a late
    answer from this worker cannot touch it."""
    return (Job.id == job_id, Job.status == "running", Job.locked_by == me, Job.attempts == attempt)


async def complete(db: AsyncSession, claimed: Claimed, me: str) -> bool:
    """Mark the claimed job done. False when it is no longer this worker's."""
    result = await db.execute(
        update(Job)
        .where(*_mine(claimed.id, me, claimed.attempt))
        .values(status="done", finished_at=func.now(), locked_by=None, locked_at=None,
                last_error=None)
    )  # fmt: skip
    await db.commit()
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def heartbeat(db: AsyncSession, claimed: Claimed, me: str) -> bool:
    """Refresh the lock of a job that is still running, so a long handler is not taken for
    a dead worker's. False when the job is no longer this worker's."""
    result = await db.execute(
        update(Job).where(*_mine(claimed.id, me, claimed.attempt)).values(locked_at=func.now())
    )
    await db.commit()
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def release(db: AsyncSession, claimed: Claimed, me: str) -> None:
    """Give the job back at once (the worker is shutting down): queued again, and the attempt
    is not counted, as the handler did not fail."""
    await db.execute(
        update(Job)
        .where(*_mine(claimed.id, me, claimed.attempt))
        .values(status="queued", attempts=Job.attempts - 1, run_after=func.now(),
                locked_by=None, locked_at=None)
    )  # fmt: skip
    await db.commit()


async def fail(
    db: AsyncSession,
    claimed: Claimed,
    me: str,
    error: BaseException | str,
    *,
    retry: bool = True,
) -> str:
    """Record a failed attempt. Returns `queued` when it will be tried again, `failed` when
    it is out of attempts, or `gone` when the job is no longer this worker's."""
    job_id = claimed.id
    message = redact_text(error)[:MAX_ERROR_CHARS] if isinstance(error, str) else _message(error)
    job = (
        await db.execute(
            select(Job)
            .where(*_mine(claimed.id, me, claimed.attempt))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if job is None:
        await db.rollback()
        return "gone"  # finished or re-claimed meanwhile: nothing to record
    job.last_error = message
    job.locked_by = None
    job.locked_at = None
    if retry and job.attempts < MAX_ATTEMPTS:
        job.status = "queued"
        job.run_after = func.now() + BACKOFF[min(job.attempts, len(BACKOFF)) - 1]
        outcome = "queued"
        # run_after and finished_at hold SQL expressions until reloaded: read nothing else
        # of them after the commit (async sessions cannot lazy-load).
    else:
        job.status = "failed"
        job.finished_at = func.now()
        outcome = "failed"
    await db.commit()
    if outcome == "failed":
        # A final failure is the alert (§22 monitoring): ids and the job type only.
        logger.error(
            "Job failed", extra={"job_id": str(job_id), "job_type": job.job_type,
                                 "attempts": job.attempts},
        )  # fmt: skip
    return outcome


async def recover_stale(db: AsyncSession) -> int:
    """Put back running jobs whose worker died: queued again, or failed after the last
    attempt. Returns how many were recovered."""
    stale = and_(Job.status == "running", Job.locked_at < func.now() - STALE_AFTER)
    retry = (
        update(Job)
        .where(stale, Job.attempts < MAX_ATTEMPTS)
        .values(status="queued", run_after=func.now(), locked_by=None, locked_at=None,
                last_error="The worker stopped before finishing this job.")
    )  # fmt: skip
    final = (
        update(Job)
        .where(stale, Job.attempts >= MAX_ATTEMPTS)
        .values(status="failed", finished_at=func.now(), locked_by=None, locked_at=None,
                last_error="The worker stopped before finishing this job.")
    )  # fmt: skip
    # rowcount is on the CursorResult; both updates run in one transaction.
    n = int((await db.execute(retry)).rowcount or 0)  # type: ignore[attr-defined]
    n += int((await db.execute(final)).rowcount or 0)  # type: ignore[attr-defined]
    await db.commit()
    return n
