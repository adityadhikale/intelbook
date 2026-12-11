# IntelBook API image (PLAN.md §21.0: Render in Stage 1, Container Apps in Stage 2).
# Build from the repository root, which also holds the template spec:
#   docker build -f apps/api/Dockerfile .
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app/apps/api
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ib
WORKDIR /app/apps/api
COPY --from=build /app/apps/api/.venv ./.venv
COPY packages/template-spec/spec /app/packages/template-spec/spec
COPY apps/api/ ./
RUN mkdir -p var/files && chown ib var/files
ENV PATH="/app/apps/api/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER ib
EXPOSE 8000
# Gunicorn with uvicorn workers (PLAN.md §20). X-Forwarded-For is trusted from any address
# because in staging and prod the API only answers requests carrying the web app's proxy
# secret (IB_PROXY_SECRET); the web host sets the header to the visitor's IP.
CMD ["sh", "-c", "exec gunicorn main:app --worker-class uvicorn_worker.UvicornWorker --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --forwarded-allow-ips '*' --timeout 60 --graceful-timeout 30"]
