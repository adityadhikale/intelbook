"""Application settings, read from environment variables prefixed IB_ (and a local .env file)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["dev", "test", "staging", "prod"]

API_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IB_",
        env_file=API_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = "dev"
    log_level: str = "INFO"

    # Hosts the API answers for (TrustedHostMiddleware) and the web origin allowed by CORS.
    allowed_hosts: list[str] = Field(default=["localhost", "127.0.0.1", "testserver"])
    web_origin: str = "http://127.0.0.1:3000"

    # Database URLs are added with the Alembic baseline (step 3).
    database_url: str | None = None

    # Integrations behind interfaces (PLAN.md §20.4, §21.0 rule 4).
    email_sender: Literal["console"] = "console"
    email_from: str = "IntelBook <no-reply@localhost>"
    file_store: Literal["local"] = "local"
    local_file_root: Path = API_ROOT / "var" / "files"
    signed_url_secret: str = "dev-only-signed-url-secret-change-me"  # noqa: S105

    @property
    def is_production_like(self) -> bool:
        return self.environment in ("staging", "prod")

    @property
    def docs_enabled(self) -> bool:
        # OpenAPI and Swagger UI are off in production (PLAN.md §20.3).
        return self.environment != "prod"

    @model_validator(mode="after")
    def _check_production(self) -> Settings:
        if self.is_production_like:
            if "*" in self.allowed_hosts:
                raise ValueError("IB_ALLOWED_HOSTS must list real hosts in staging and prod")
            if self.signed_url_secret.startswith("dev-only"):
                raise ValueError("IB_SIGNED_URL_SECRET must be set in staging and prod")
            if self.email_sender == "console":
                raise ValueError("The console email sender is for development only")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
