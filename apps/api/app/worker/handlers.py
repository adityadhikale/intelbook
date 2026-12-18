"""Job handlers by job type (PLAN.md §20.5). Each is idempotent. They join with their
features: process_upload (M4), recompute_client (Phase 2), generate_report, expire_uploads,
send_email."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.services.upload_processing import process_upload
from app.storage.file_store import LocalFileStore
from app.template.spec import load_spec
from app.worker.runner import Handler


def build_handlers(settings: Settings) -> dict[str, Handler]:
    store = LocalFileStore(settings.local_file_root, settings.signed_url_secret)

    async def _process_upload(
        factory: async_sessionmaker[AsyncSession], payload: dict[str, Any]
    ) -> None:
        await process_upload(
            factory,
            store,
            lambda version: load_spec(settings.template_spec_dir, version),
            uuid.UUID(payload["upload_id"]),
        )

    return {"process_upload": _process_upload}
