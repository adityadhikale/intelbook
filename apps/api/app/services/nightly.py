"""The nightly jobs (PLAN.md §9, §22.6, §25.4), run by the worker after 01:00 IST:

- expire_uploads: uploads left in review for `upload_review_expiry_days` are discarded;
- verify_audit: the audit chain is checked and the result recorded; a break emails Admins;
- purge_sessions: sign-in sessions go 30 days after they expired;
- recompute_client: the daily account values (services/daily_values.py).

queue_nightly() is called about once a minute and adds each job once per night. A worker that
was off at 01:00 catches up when it starts.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.job import Job
from app.models.upload import Upload
from app.services import app_settings, jobs
from app.services.audit import AuditEvent, record_verification, verify_chain, write_audit
from app.services.clients import IST
from app.services.notices import AUDIT_BROKEN, queue_admin_notice

logger = logging.getLogger("intelbook.nightly")

NIGHTLY_JOBS = ("expire_uploads", "verify_audit", "purge_sessions", "recompute_client")
START_HOUR = 1  # IST
LOCK = 0x69626E6967687400  # "ibnight": two workers never queue the same night twice
EXPIRED = "expired"

Factory = async_sessionmaker[AsyncSession]


async def queue_nightly(factory: Factory) -> int:
    """Queue what this night still needs. Returns how many jobs were added."""
    async with factory() as db:
        if not (await db.execute(select(func.pg_try_advisory_xact_lock(LOCK)))).scalar_one():
            return 0
        now = (await db.execute(select(func.now()))).scalar_one()
        night = (now.astimezone(IST) - timedelta(hours=START_HOUR)).date().isoformat()
        there = set(
            (
                await db.execute(
                    select(Job.job_type).where(
                        Job.job_type.in_(NIGHTLY_JOBS), Job.payload["night"].astext == night
                    )
                )
            ).scalars()
        )
        missing = [job_type for job_type in NIGHTLY_JOBS if job_type not in there]
        for job_type in missing:
            await jobs.enqueue(db, job_type, {"night": night}, commit=False)
        await db.commit()
        return len(missing)


async def expire_uploads(factory: Factory) -> int:
    """Discard uploads nobody finished reviewing, one short transaction each. The days count
    from the last time the file was read, so an upload somebody works on stays."""
    async with factory() as db:
        days = await app_settings.whole_number(db, "upload_review_expiry_days")
    done = 0
    while True:
        async with factory() as db:
            upload = (
                await db.execute(
                    select(Upload)
                    .where(
                        Upload.status == "review_required",
                        func.coalesce(Upload.processed_at, Upload.uploaded_at)
                        < func.now() - timedelta(days=days),
                    )
                    .order_by(Upload.uploaded_at)
                    .limit(1)
                    # One being committed or discarded right now is left alone.
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if upload is None:
                break
            upload.status = "discarded"
            upload.discarded_at, upload.discard_reason = func.now(), EXPIRED
            upload.data_version += 1
            await write_audit(
                db,
                AuditEvent(
                    event_type="UPLOAD_EXPIRED",
                    entity_type="upload",
                    entity_id=upload.id,
                    client_id=upload.client_id,
                    batch_id=upload.id,
                    after_state={"days": days},
                    reason=EXPIRED,
                ),
            )
            await db.commit()
            done += 1
    if done:
        logger.info("Uploads expired", extra={"count": done})
    return done


async def verify_audit(factory: Factory) -> bool:
    """Check the whole chain and record the result; tell every Admin when it is broken."""
    async with factory() as db:
        report = await verify_chain(db)
        if not report.ok:
            await queue_admin_notice(db, AUDIT_BROKEN, {"broken_at_id": report.broken_at_id})
        await record_verification(db, report)
        await db.commit()
    if not report.ok:
        logger.error("Audit chain broken", extra={"broken_at_id": report.broken_at_id})
    return report.ok


async def purge_sessions(factory: Factory) -> int:
    """ib_app cannot delete rows: ib_purge_sessions() (migration 0021) does it, and only it."""
    async with factory() as db:
        gone = (await db.execute(text("SELECT public.ib_purge_sessions()"))).scalar_one()
        await db.commit()
    if gone:
        logger.info("Old sessions removed", extra={"count": gone})
    return int(gone)
