"""Application settings, read from environment variables prefixed IB_ (and a local .env file)."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["dev", "test", "staging", "prod"]

API_ROOT = Path(__file__).resolve().parents[2]
# base64 of "dev-only-field-key-change-me-000": a fixed development key, refused in prod.
DEV_FIELD_KEY = "ZGV2LW9ubHktZmllbGQta2V5LWNoYW5nZS1tZS0wMDA="
# base64 of "dev-only-pan-hash-key-change-me-": the development PAN hash key, refused in prod.
DEV_PAN_HASH_KEY = "ZGV2LW9ubHktcGFuLWhhc2gta2V5LWNoYW5nZS1tZS0="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IB_",
        env_file=API_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Validation errors must never echo settings values (passwords, URLs).
        hide_input_in_errors=True,
    )

    environment: Environment = "dev"
    log_level: str = "INFO"

    # Hosts the API answers for (TrustedHostMiddleware) and the web origin allowed by CORS.
    allowed_hosts: list[str] = Field(default=["localhost", "127.0.0.1", "testserver"])
    web_origin: str = "http://127.0.0.1:3000"
    # Stage 1: the web app forwards /api/* to the API and adds this secret in the
    # X-IB-Proxy-Secret header; when it is set, the API refuses requests without it, so the API
    # cannot be called around the web app (PLAN.md §21.0). Required in staging and prod.
    proxy_secret: str | None = None

    # Database (PLAN.md §18.1, §21.0). SQLAlchemy URLs, e.g. postgresql+asyncpg://...?ssl=require
    # The app connects as ib_app; migrations run as ib_owner. The admin URL (postgres) is used
    # only by `python -m app.cli bootstrap-db`, which creates the two roles and sets their
    # passwords from IB_OWNER_PASSWORD and IB_APP_PASSWORD.
    database_url: str | None = None
    database_migration_url: str | None = None
    database_admin_url: str | None = None
    owner_password: str | None = None
    app_password: str | None = None
    # PLAN.md §20: pool size 10, overflow 10 per process. Lower them where the pooler allows
    # fewer clients (the Supabase dev project allows 15 in session mode).
    db_pool_size: int = 10
    db_max_overflow: int = 10

    # Integrations behind interfaces (PLAN.md §20.4, §21.0 rule 4).
    email_sender: Literal["console", "resend"] = "console"
    email_from: str = "IntelBook <no-reply@localhost>"
    resend_api_key: str | None = None
    # local: on disk (development). supabase: private buckets ib-uploads and ib-reports; the
    # secret key is for the backend only.
    file_store: Literal["local", "supabase"] = "local"
    supabase_url: str | None = None
    supabase_secret_key: str | None = None
    local_file_root: Path = API_ROOT / "var" / "files"
    # Fetch the daily price files from NSE, BSE and AMFI. Off until CREST has confirmed that their
    # terms allow it (PLAN.md §31 item 3); files can be loaded with `load-market-data` meanwhile.
    market_downloads: bool = False
    # The Excel template spec JSON (PLAN.md §9.7): one file per version, e.g. IB-T1.0.json.
    template_spec_dir: Path = API_ROOT.parent.parent / "packages" / "template-spec" / "spec"
    signed_url_secret: str = "dev-only-signed-url-secret-change-me"  # noqa: S105

    # Auth (PLAN.md M1, §22.1, §22.4). JWTs are HS256 with a `kid` header for rotation:
    # IB_JWT_SECRET signs new tokens under IB_JWT_KID; IB_JWT_OLD_SECRETS ({"kid": "secret"})
    # still verifies tokens signed before a rotation.
    jwt_secret: str = "dev-only-jwt-secret-change-me-0000000000000000"  # noqa: S105
    jwt_kid: str = "1"
    jwt_old_secrets: dict[str, str] = Field(default_factory=dict)
    # AES-256-GCM key for MFA secrets and PAN: base64 of 32 bytes. IB_FIELD_KEY_VERSION is
    # written with every value; IB_FIELD_OLD_KEYS ({"version": "base64 key"}) still decrypts.
    field_encryption_key: str = DEV_FIELD_KEY
    field_key_version: int = 1
    field_old_keys: dict[int, str] = Field(default_factory=dict)
    # HMAC-SHA256 key for pan_hash (§22.4), kept apart from the encryption key: base64 of 32
    # bytes. It finds the same PAN twice without decrypting; changing it means re-hashing.
    pan_hash_key: str = DEV_PAN_HASH_KEY
    # The refresh cookie is Secure everywhere; browsers accept Secure cookies on localhost.
    cookie_secure: bool = True

    @property
    def is_production_like(self) -> bool:
        return self.environment in ("staging", "prod")

    @property
    def docs_enabled(self) -> bool:
        # OpenAPI and Swagger UI are off in production (PLAN.md §20.3).
        return self.environment != "prod"

    @model_validator(mode="after")
    def _check_production(self) -> Settings:
        for name, key in (
            ("IB_RESEND_API_KEY", self.resend_api_key),
            ("IB_SUPABASE_SECRET_KEY", self.supabase_secret_key),
        ):
            # Sent in a header. A pasted line break would put the key into an error message.
            if key and not re.fullmatch(r"[A-Za-z0-9._-]+", key):
                raise ValueError(f"{name} has a space, a line break or another wrong character")
        if self.email_sender == "resend" and not self.resend_api_key:
            raise ValueError("IB_RESEND_API_KEY must be set to send email with Resend")
        if self.file_store == "supabase":
            if not self.supabase_url or not self.supabase_secret_key:
                raise ValueError(
                    "IB_SUPABASE_URL and IB_SUPABASE_SECRET_KEY must be set to keep files in "
                    "Supabase Storage"
                )
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+/?", self.supabase_url):
                raise ValueError("IB_SUPABASE_URL must be https://<project>.supabase.co")
        if self.proxy_secret is not None and len(self.proxy_secret) < 32:
            raise ValueError("IB_PROXY_SECRET must be 32+ characters")
        if self.is_production_like:
            if not self.database_url:
                raise ValueError("IB_DATABASE_URL must be set in staging and prod")
            if "*" in self.allowed_hosts:
                raise ValueError("IB_ALLOWED_HOSTS must list real hosts in staging and prod")
            if self.signed_url_secret.startswith("dev-only"):
                raise ValueError("IB_SIGNED_URL_SECRET must be set in staging and prod")
            if self.jwt_secret.startswith("dev-only") or len(self.jwt_secret) < 32:
                raise ValueError("IB_JWT_SECRET must be set (32+ characters) in staging and prod")
            if self.field_encryption_key == DEV_FIELD_KEY:
                raise ValueError("IB_FIELD_ENCRYPTION_KEY must be set in staging and prod")
            if self.pan_hash_key == DEV_PAN_HASH_KEY:
                raise ValueError("IB_PAN_HASH_KEY must be set in staging and prod")
            if self.pan_hash_key == self.field_encryption_key:
                raise ValueError("IB_PAN_HASH_KEY must differ from IB_FIELD_ENCRYPTION_KEY")
            if not self.cookie_secure:
                raise ValueError("IB_COOKIE_SECURE must stay on in staging and prod")
            if self.email_sender == "console":
                raise ValueError("The console email sender is for development only")
            if self.email_from.rstrip(">").endswith("@localhost"):
                raise ValueError("IB_EMAIL_FROM must be a CREST sender address in staging and prod")
            if not self.proxy_secret:
                raise ValueError("IB_PROXY_SECRET must be set in staging and prod")
            if self.file_store == "local":  # the host's disk is wiped on every deploy
                raise ValueError("The local file store is for development only")
            if not self.web_origin.startswith("https://"):  # invite and reset links use it
                raise ValueError("IB_WEB_ORIGIN must be the https address of the web app")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
