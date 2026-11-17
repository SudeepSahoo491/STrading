# syntax=docker/dockerfile:1.7
# STrading backend images. No secrets are baked in: configuration arrives through STRADING_*
# environment variables at runtime (Secret Manager in the cloud, D-022).
#
#   docker build .                  -> the consumer API (target "runtime", the default)
#   docker build --target media .   -> the media-processor worker (D-034, P4)
#   (the API image also runs the P6 order-jobs worker: python -m strading.jobs.worker)
#
# The API image contains no media tools: ffmpeg, Chromaprint and Pillow live only in the
# worker image, which has its own database login and service account (D-047 item 11).

FROM python:3.12.14-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Debian security updates at build time (D-127): the deploy gate refuses an image with a fixable
# critical or high finding, and the base image lags behind the published fixes.
RUN apt-get update \
    && apt-get -y upgrade --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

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

# ---- build for the worker: the same lock plus the "media" extra (Pillow, NumPy) ---------
FROM builder AS media-builder
RUN uv sync --frozen --no-dev --no-editable --extra media

# ---- the admin web (P10, D-087), built only when the source is passed in -------------------
# `docker build --build-context admin-web-src=../admin-web .` builds it; without that context the
# stage below sees an empty scratch image and produces an empty directory, so local builds
# (compose, whose context is ./backend) are unchanged. The admin API serves it only when
# STRADING_ADMIN_WEB_DIST_DIR is set (cloud: the Super Admin's one-time bootstrap, D-083).
FROM scratch AS admin-web-src
FROM node:24.19.0-alpine3.24 AS admin-web-build
WORKDIR /web
COPY --from=admin-web-src / ./
RUN if [ -f package.json ]; then npm ci --no-audit --no-fund && npm run build; else mkdir -p dist; fi

# ---- shared runtime base: no build tools, non-root user ---------------------------------
FROM base AS app-base
RUN groupadd --system app && useradd --system --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}"

# ---- media-processor worker (compose profile "media") -----------------------------------
FROM app-base AS media
# ffmpeg/ffprobe (video frames), fpcalc (Chromaprint audio fingerprints), tesseract (payment
# screenshot OCR, P6 D-060; English data included). prlimit (util-linux) is part of the base
# system and bounds each parser run (D-047 item 6). clamd and freshclam (Debian security-
# maintained) run inside this container in the cloud, with signatures copied from the private
# mirror bucket (D-127, F7); locally compose still uses the separate ClamAV container.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools tesseract-ocr \
       clamav-daemon clamav-freshclam \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/media-work && chown app:app /app/media-work && chmod 700 /app/media-work
COPY --from=media-builder /app/.venv /app/.venv
USER app
CMD ["python", "-m", "strading.media.worker"]

# ---- consumer API (default target) -------------------------------------------------------
FROM app-base AS runtime
# /app/local-keys is an empty mount point for the local-only key volume (compose.yaml);
# it stays empty and unused in the cloud.
RUN mkdir -p /app/local-keys && chown app:app /app/local-keys && chmod 700 /app/local-keys
COPY --from=builder /app/.venv /app/.venv
# Migrations ship in the image so the same artifact can run `alembic upgrade head` (migrate job).
COPY alembic.ini ./
COPY migrations ./migrations
# The built admin web (empty unless the source was passed in); read-only, owned by root.
COPY --from=admin-web-build /web/dist /app/admin-web-dist
USER app
EXPOSE 8000
# Uvicorn's access log is disabled: the app writes its own masked access log without
# query strings. STRADING_ENV must be provided by the environment (no default).
CMD ["uvicorn", "--factory", "strading.api.main:create_api_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
