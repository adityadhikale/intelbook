"""Job handlers by job type (PLAN.md §20.5). Each is idempotent. They join with their
features: process_upload (M4), generate_report (M10), send_email (Admin notices), the nightly
expire_uploads, verify_audit and purge_sessions, load_market_data (M12), recompute_client
(daily account values)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.services import daily_values, nightly, reports, totals
from app.services.email import email_sender
from app.services.marketdata import schedule
from app.services.marketdata import service as marketdata
from app.services.notices import send_notice
from app.services.template_versions import accepted_specs
from app.services.upload_processing import fail_abandoned, process_upload
from app.storage.file_store import file_store
from app.template.spec import LoadedSpec, TemplateSpecError
from app.worker.runner import Handler

logger = logging.getLogger("intelbook.worker")


def _unavailable(version: str) -> LoadedSpec:
    raise RuntimeError("the template specs are not available")


def build_handlers(settings: Settings) -> dict[str, Handler]:
    store = file_store(settings)
    sender = email_sender(settings)

    async def _process_upload(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        async with factory() as db:
            try:
                specs = await accepted_specs(db, settings.template_spec_dir)
            except TemplateSpecError:
                logger.exception("Template spec")
                specs = _unavailable  # the upload is marked failed, so it can be run again
        await process_upload(factory, store, specs, uuid.UUID(payload["upload_id"]))

    async def _generate_report(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await reports.generate(factory, store, uuid.UUID(payload["report_id"]))

    async def _send_email(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await send_notice(factory, sender, payload)

    async def _expire_uploads(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await nightly.expire_uploads(factory)

    async def _verify_audit(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await nightly.verify_audit(factory)

    async def _purge_sessions(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await nightly.purge_sessions(factory)

    async def _load_market_data(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await marketdata.run_job(factory, payload, settings.market_downloads)

    async def _recompute_client(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await daily_values.run_job(factory, payload)
        if payload.get("client_id"):
            async with factory() as db:
                await totals.queue(db)
                await db.commit()

    async def _performance_totals(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await totals.recompute(factory)

    return {
        "process_upload": _process_upload,
        "generate_report": _generate_report,
        "send_email": _send_email,
        "expire_uploads": _expire_uploads,
        "verify_audit": _verify_audit,
        "purge_sessions": _purge_sessions,
        "load_market_data": _load_market_data,
        "recompute_client": _recompute_client,
        "performance_totals": _performance_totals,
    }


async def upkeep(factory: async_sessionmaker[AsyncSession], *, downloads: bool = False) -> None:
    """What the worker does about once a minute besides the jobs. `downloads`: load the daily
    price files on schedule."""
    try:
        await reports.fail_abandoned(factory)
    except Exception:  # must not keep the nightly jobs from being queued
        logger.exception("Closing abandoned reports failed")
    try:
        await fail_abandoned(factory)
    except Exception:
        logger.exception("Closing abandoned uploads failed")
    try:
        await marketdata.close_cut_off(factory)
        await marketdata.tell_lost(factory)
    except Exception:
        logger.exception("Closing cut-off market-data runs failed")
    if downloads:
        try:
            await schedule.queue_due(factory)
        except Exception:
            logger.exception("Queueing the daily price loads failed")
    await nightly.queue_nightly(factory)
