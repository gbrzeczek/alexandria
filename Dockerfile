# syntax=docker/dockerfile:1.7

# --- Stage 1: build the Vue SPA -------------------------------------------------------------
FROM node:22-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Stage 2: Python runtime (API + static SPA + worker) ------------------------------------
FROM python:3.12-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv

# Calibre's ebook-convert for MOBI/AZW3/FB2/DOCX/RTF/TXT. Debian's package without recommends
# skips the GUI extras; docs, man pages and locales are dropped to keep the layer small.
RUN apt-get update \
    && apt-get install -y --no-install-recommends calibre fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* /usr/share/doc/* /usr/share/man/* \
        /usr/share/calibre/localization/locales.zip /usr/share/locale/*/LC_MESSAGES/calibre* \
    && ebook-convert --version

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    ALEXANDRIA_DATA_DIR=/data \
    ALEXANDRIA_STATIC_DIR=/app/static \
    QT_QPA_PLATFORM=offscreen \
    PATH="/app/backend/.venv/bin:$PATH"

WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
# The uv cache stays in a build cache mount, out of the image.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

COPY backend/ ./
COPY --from=frontend /src/frontend/dist /app/static

RUN useradd --system --uid 1000 --home /app alexandria \
    && mkdir -p /data && chown alexandria /data
USER alexandria

VOLUME ["/data"]
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
