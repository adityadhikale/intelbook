"""IntelBook API application factory (PLAN.md §20.3)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.route_guard import check_routes
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import ProxySecretMiddleware, RequestContextMiddleware
from app.core.ratelimit import RateLimiter
from app.core.security.crypto import FieldCipher
from app.core.security.pan import PanGuard
from app.core.security.tokens import TokenService
from app.db.guards import check_delete_guard
from app.db.session import create_engine, session_factory
from app.router import API_PREFIX, api_router
from app.services.auth import AuthServices
from app.services.email import ConsoleEmailSender, EmailSender, ResendEmailSender
from app.storage.file_store import LocalFileStore


def _operation_id(route: APIRoute) -> str:
    """Short, stable OpenAPI operation IDs ("auth_me", "admin_list_users"): the web app's
    generated client names its functions after them."""
    return f"{route.tags[0]}_{route.name}" if route.tags else route.name


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.session_factory = session_factory(engine) if engine else None
        if engine is not None and settings.environment == "prod":
            await check_delete_guard(engine)
        try:
            yield
        finally:
            if engine is not None:
                await engine.dispose()

    docs = settings.docs_enabled
    openapi_url = f"{API_PREFIX}/openapi.json" if docs else None
    docs_url = f"{API_PREFIX}/docs" if docs else None
    app = FastAPI(
        title="IntelBook API",
        version="0.1.0",
        openapi_url=openapi_url,
        docs_url=docs_url,
        redoc_url=None,
        lifespan=lifespan,
        generate_unique_id_function=_operation_id,
    )
    app.state.settings = settings
    app.state.engine = None
    app.state.session_factory = None
    app.state.email_sender = _email_sender(settings)
    app.state.file_store = LocalFileStore(
        settings.local_file_root, settings.signed_url_secret, f"{API_PREFIX}/files"
    )
    cipher = FieldCipher(
        settings.field_encryption_key, settings.field_key_version, settings.field_old_keys
    )
    app.state.auth = AuthServices(
        tokens=TokenService(settings.jwt_secret, settings.jwt_kid, settings.jwt_old_secrets),
        cipher=cipher,
        email=app.state.email_sender,
        web_origin=settings.web_origin,
    )
    app.state.pan = PanGuard(cipher, settings.pan_hash_key)
    # PLAN.md §22.8: login 10/min per IP and per email; one-time links and MFA codes likewise.
    app.state.rate_limits = {
        "login": RateLimiter(limit=10, window_seconds=60),
        # Holder saves that carry a PAN, per user (app/api/endpoints/holders.py).
        "pan": RateLimiter(limit=30, window_seconds=600),
        "report": RateLimiter(limit=20, window_seconds=3600),
        "token": RateLimiter(limit=10, window_seconds=60),
    }

    register_error_handlers(app)
    app.include_router(api_router)
    check_routes(app)

    # Starlette runs the last-added middleware first. Effective order, outermost first:
    # request context (ID, logging, security headers, last-resort errors) -> trusted host ->
    # proxy secret (when set) -> CORS.
    # Proxy headers are handled by the server (uvicorn --proxy-headers).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "If-Match"],
        expose_headers=["X-Request-ID"],
    )
    if settings.proxy_secret:
        app.add_middleware(
            ProxySecretMiddleware,
            secret=settings.proxy_secret,
            open_paths=frozenset({f"{API_PREFIX}/health", f"{API_PREFIX}/health/ready"}),
        )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        RequestContextMiddleware,
        hsts=settings.is_production_like,
        docs_paths=frozenset(p for p in (openapi_url, docs_url) if p),
    )
    return app


def _email_sender(settings: Settings) -> EmailSender:
    if settings.email_sender == "resend" and settings.resend_api_key:  # key checked by Settings
        return ResendEmailSender(settings.email_from, settings.resend_api_key)
    return ConsoleEmailSender(settings.email_from)


app = create_app()
