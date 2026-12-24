"""In-process sliding-window rate limits (PLAN.md §22.8).

Login: 10 per minute per IP and per email; every signed-in request: 600 per minute per user;
uploads: 10 per minute per user (app.state.rate_limits in main.py). Limits are per process:
with two web workers they are up to twice as loose, accepted for Stage 1 (infra/README.md). A
shared store is needed once there are several instances.
"""

from __future__ import annotations

import time
from collections import deque
from threading import Lock

from app.core.errors import AppError


class RateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        message: str = "Too many attempts. Wait a minute and try again.",
    ) -> None:
        self.limit = limit
        self.message = message
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = Lock()

    def hit(self, key: str, now: float | None = None) -> bool:
        """Record one attempt for `key`. Returns False when the limit is already reached."""
        moment = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= moment - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(moment)
            if len(self._hits) > 50_000:  # keep memory bounded
                self._prune(moment)
            return True

    def _prune(self, moment: float) -> None:
        stale = [k for k, v in self._hits.items() if not v or v[-1] <= moment - self.window]
        for key in stale:
            del self._hits[key]

    def check(self, *keys: str) -> None:
        """Raise 429 if any key is over its limit. Every key is counted."""
        allowed = [self.hit(key) for key in keys]
        if not all(allowed):
            raise AppError(
                429,
                self.message,
                [{"code": "RATE_LIMITED"}],
                headers={"Retry-After": str(int(self.window))},
            )
