"""Claim jobs and run their handlers (PLAN.md §20.5).

Each step uses its own short transaction: claim (commit), run the handler in a fresh session,
then record done or the failure. No transaction stays open while a handler works, so a slow
job does not hold a database connection's locks, and a crash leaves the job `running` for
recover_stale() to put back.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import jobs

logger = logging.getLogger("intelbook.worker")

# A handler gets a session factory and the job's payload. It must be idempotent: a job can
# run twice (a retry, a worker that died after finishing).
Handler = Callable[[async_sessionmaker[AsyncSession], dict[str, Any]], Awaitable[None]]


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


async def _heartbeat(
    factory: async_sessionmaker[AsyncSession], claimed: jobs.Claimed, me: str, every: float
) -> None:
    """While a handler runs, keep its lock fresh so another worker does not take it."""
    while True:
        await asyncio.sleep(every)
        try:
            async with factory() as db:
                if not await jobs.heartbeat(db, claimed, me):
                    return  # no longer ours
        except Exception:
            logger.warning("Heartbeat failed", extra={"job_id": str(claimed.id)})


async def _release(
    factory: async_sessionmaker[AsyncSession], claimed: jobs.Claimed, me: str
) -> None:
    try:
        async with factory() as db:
            await jobs.release(db, claimed, me)
    except Exception:
        logger.warning("Could not release job", extra={"job_id": str(claimed.id)})


async def run_one(
    factory: async_sessionmaker[AsyncSession],
    handlers: Mapping[str, Handler],
    me: str,
    *,
    heartbeat_seconds: float = jobs.STALE_AFTER.total_seconds() / 3,
) -> bool:
    """Run the next due job. Returns False when there was none."""
    async with factory() as db:
        claimed = await jobs.claim_next(db, me)
    if claimed is None:
        return False
    logger.info(
        "Job started",
        extra={"job_id": str(claimed.id), "job_type": claimed.job_type, "attempt": claimed.attempt},
    )
    handler = handlers.get(claimed.job_type)
    beat = asyncio.create_task(_heartbeat(factory, claimed, me, heartbeat_seconds))
    try:
        if handler is None:
            # No retry: waiting will not give it a handler.
            async with factory() as db:
                await jobs.fail(db, claimed, me, "No handler for this job type.", retry=False)
            return True
        await handler(factory, claimed.payload)
    except asyncio.CancelledError:
        # Shutdown mid-job: hand the job back now rather than leave it for recover_stale().
        await asyncio.shield(_release(factory, claimed, me))
        raise
    except Exception as exc:
        async with factory() as db:
            outcome = await jobs.fail(db, claimed, me, exc)
        logger.warning(
            "Job attempt failed",
            extra={"job_id": str(claimed.id), "job_type": claimed.job_type, "next": outcome},
        )
        return True
    finally:
        beat.cancel()
    async with factory() as db:
        if await jobs.complete(db, claimed, me):
            logger.info("Job done", extra={"job_id": str(claimed.id), "job_type": claimed.job_type})
        else:
            logger.warning("Job lock lost", extra={"job_id": str(claimed.id)})
    return True


async def run_forever(
    factory: async_sessionmaker[AsyncSession],
    handlers: Mapping[str, Handler],
    *,
    stop: asyncio.Event,
    poll_seconds: float = 2.0,
    me: str | None = None,
    upkeep: Callable[[async_sessionmaker[AsyncSession]], Awaitable[None]] | None = None,
) -> None:
    """Work through due jobs, then wait `poll_seconds` for more; stops when `stop` is set,
    after the job in hand. `upkeep` runs about once a minute."""
    me = me or worker_id()
    last_recovery = 0.0
    loop = asyncio.get_running_loop()
    logger.info("Worker started", extra={"worker": me})
    while not stop.is_set():
        try:
            if loop.time() - last_recovery > 60:
                last_recovery = loop.time()
                async with factory() as db:
                    recovered = await jobs.recover_stale(db)
                if recovered:
                    logger.warning("Recovered stale jobs", extra={"count": recovered})
                if upkeep is not None:
                    await upkeep(factory)
            if await run_one(factory, handlers, me):
                continue  # more may be due: no wait
        except Exception:
            # The database is unreachable or similar: keep the worker alive and try again.
            logger.exception("Worker loop error")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
    logger.info("Worker stopped", extra={"worker": me})
