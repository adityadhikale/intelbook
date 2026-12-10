"""IntelBook API application factory."""

from fastapi import FastAPI

from app.router import api_router


def create_app() -> FastAPI:
    app = FastAPI(title="IntelBook API", version="0.1.0")
    app.include_router(api_router)
    return app


app = create_app()
