"""IntelBook API application factory (PLAN.md §20.3)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.route_guard import check_routes
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.session import create_engine, session_factory
from app.router import API_PREFIX, api_router
from app.services.email import ConsoleEmailSender
from app.storage.file_store import LocalFileStore


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.session_factory = session_factory(engine) if engine else None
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
    )
    app.state.settings = settings
    app.state.engine = None
    app.state.session_factory = None
    app.state.email_sender = ConsoleEmailSender(settings.email_from)
    app.state.file_store = LocalFileStore(settings.local_file_root, settings.signed_url_secret)

    register_error_handlers(app)
    app.include_router(api_router)
    check_routes(app)

    # Starlette runs the last-added middleware first. Effective order, outermost first:
    # request context (ID, logging, security headers, last-resort errors) -> trusted host -> CORS.
    # Proxy headers are handled by the server (uvicorn --proxy-headers); rate limits arrive
    # with login (step 5).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "If-Match"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        RequestContextMiddleware,
        hsts=settings.is_production_like,
        docs_paths=frozenset(p for p in (openapi_url, docs_url) if p),
    )
    return app


app = create_app()
