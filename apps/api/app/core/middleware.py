"""Request context middleware: request ID, structured request log, security headers, and a
last-resort handler that returns the standard envelope instead of a bare 500.

Written as plain ASGI middleware so it wraps every response, including unhandled errors.
"""

from __future__ import annotations

import hmac
import logging
import re
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.envelope import error_response
from app.core.logging import request_id_var

logger = logging.getLogger("intelbook.request")

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

BASE_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cache-Control": "no-store",
}
API_CSP = "default-src 'none'; frame-ancestors 'none'"
HSTS = "max-age=31536000; includeSubDomains"


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool, docs_paths: frozenset[str]) -> None:
        self.app = app
        self.hsts = hsts
        self.docs_paths = docs_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = _header(scope, b"x-request-id")
        request_id = incoming if incoming and _VALID_REQUEST_ID.match(incoming) else None
        request_id = request_id or str(uuid.uuid4())
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        response_started = False
        path: str = scope.get("path", "")

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                for name, value in BASE_SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                if path not in self.docs_paths:
                    headers.setdefault("Content-Security-Policy", API_CSP)
                if self.hsts:
                    headers.setdefault("Strict-Transport-Security", HSTS)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            logger.exception("Unhandled error")
            if response_started:
                raise
            response = error_response(500, "Something went wrong. Please try again.")
            await response(scope, receive, send_wrapper)
        finally:
            logger.info(
                "request",
                extra={
                    "method": scope.get("method"),
                    "path": path,  # path only: query strings are never logged
                    "status": status_code,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)


PROXY_SECRET_HEADER = b"x-ib-proxy-secret"


class ProxySecretMiddleware:
    """Refuses requests that did not come through the web app (PLAN.md §21.0, Stage 1).

    The web app forwards /api/* to the API and adds the shared secret; a request made straight
    to the API host gets 403. Health checks stay open for the host's own probes. Client IPs
    come from X-Forwarded-For (uvicorn --proxy-headers), which can be trusted only because
    every other request has passed through the web app's host.
    """

    def __init__(self, app: ASGIApp, *, secret: str, open_paths: frozenset[str]) -> None:
        self.app = app
        self.secret = secret.encode("utf-8")
        self.open_paths = open_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path", "") in self.open_paths:
            await self.app(scope, receive, send)
            return
        given = (_header(scope, PROXY_SECRET_HEADER) or "").encode("latin-1")
        if not hmac.compare_digest(given, self.secret):
            response = error_response(403, "Requests must come through IntelBook.")
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _header(scope: Scope, name: bytes) -> str | None:
    headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1")
    return None
