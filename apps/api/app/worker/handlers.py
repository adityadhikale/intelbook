"""Job handlers by job type (PLAN.md §20.5). Each is idempotent. They join with their
features: process_upload (M4), recompute_client (Phase 2), generate_report, expire_uploads,
send_email."""

from __future__ import annotations

from app.worker.runner import Handler

HANDLERS: dict[str, Handler] = {}
