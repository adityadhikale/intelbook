"""`python -m app.worker`: the job runner process (PLAN.md §20.5, Render `ib-worker`)."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sys
from functools import partial

from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import session_factory
from app.worker.handlers import build_handlers, upkeep
from app.worker.runner import run_forever


async def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    if not settings.database_url:
        print("Missing settings: IB_DATABASE_URL", file=sys.stderr)
        return 2
    # One job at a time and one handler session: a small pool is enough.
    engine = create_async_engine(
        settings.database_url,
        pool_size=3,  # the handler's session, the heartbeat and the loop
        max_overflow=1,
        pool_pre_ping=True,
        # A failed statement's error text must not echo its values into last_error.
        hide_parameters=True,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Not available on Windows event loops; Ctrl+C still stops the process there.
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    try:
        await run_forever(session_factory(engine), build_handlers(settings), stop=stop,
                          upkeep=partial(upkeep, downloads=settings.market_downloads))  # fmt: skip
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
