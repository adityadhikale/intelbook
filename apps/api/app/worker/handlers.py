"""Job handlers by job type (PLAN.md §20.5). Each is idempotent. They join with their
features: process_upload (M4), generate_report (M10), recompute_client (Phase 2), expire_uploads,
send_email."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.services import reports
from app.services.template_versions import accepted_specs
from app.services.upload_processing import process_upload
from app.storage.file_store import LocalFileStore
from app.template.spec import LoadedSpec, TemplateSpecError
from app.worker.runner import Handler

logger = logging.getLogger("intelbook.worker")


def _unavailable(version: str) -> LoadedSpec:
    raise RuntimeError("the template specs are not available")


def build_handlers(settings: Settings) -> dict[str, Handler]:
    store = LocalFileStore(settings.local_file_root, settings.signed_url_secret)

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

    return {"process_upload": _process_upload, "generate_report": _generate_report}
