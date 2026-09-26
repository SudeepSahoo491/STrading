# syntax=docker/dockerfile:1.7
# STrading backend image (consumer API). No secrets are baked in: configuration arrives
# through STRADING_* environment variables at runtime (Secret Manager in the cloud, D-022).

FROM python:3.12.14-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# ---- build: resolve the locked dependencies into /app/.venv -----------------------------
FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---- runtime: no build tools, non-root user ---------------------------------------------
FROM base AS runtime
# /app/local-keys is an empty mount point for the local-only key volume (compose.yaml);
# it stays empty and unused in the cloud.
RUN groupadd --system app && useradd --system --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/local-keys && chown app:app /app/local-keys && chmod 700 /app/local-keys
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
# Migrations ship in the image so the same artifact can run `alembic upgrade head` (migrate job).
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH="/app/.venv/bin:${PATH}"
USER app
EXPOSE 8000
# Uvicorn's access log is disabled: the app writes its own masked access log without
# query strings. STRADING_ENV must be provided by the environment (no default).
CMD ["uvicorn", "--factory", "strading.api.main:create_api_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
