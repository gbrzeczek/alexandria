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

# Calibre's ebook-convert for MOBI/AZW3/FB2/DOCX/RTF/TXT: the official self-contained build,
# pinned and checked against SHA-256 digests (verified against both calibre-ebook.com and
# GitHub's release digests). To upgrade, bump the version and both digests.
ARG TARGETARCH
ARG CALIBRE_VERSION=9.19.0
ARG CALIBRE_SHA256_AMD64=35c1cbda1a2548aceeb89cb0a4be47a36025b5dc102ac046f7eaf98ba46a452d
ARG CALIBRE_SHA256_ARM64=8de5c5d3af3f28e0227e215a27e8d69c14c50a38cc3065b249996997df392a2f
RUN set -eux; \
    case "$TARGETARCH" in \
        amd64) arch=x86_64; sha="$CALIBRE_SHA256_AMD64" ;; \
        arm64) arch=arm64; sha="$CALIBRE_SHA256_ARM64" ;; \
        *) echo "unsupported architecture $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl xz-utils \
        libegl1 libopengl0 libglx0 libxcb-cursor0 libxkbcommon0 libfontconfig1 libnss3 fonts-dejavu-core; \
    curl -fsSL -o /tmp/calibre.txz \
        "https://download.calibre-ebook.com/${CALIBRE_VERSION}/calibre-${CALIBRE_VERSION}-${arch}.txz"; \
    echo "${sha}  /tmp/calibre.txz" | sha256sum -c -; \
    mkdir -p /opt/calibre; tar -xJf /tmp/calibre.txz -C /opt/calibre; rm /tmp/calibre.txz; \
    ln -s /opt/calibre/ebook-convert /usr/local/bin/ebook-convert; \
    apt-get purge -y curl xz-utils; apt-get autoremove -y; rm -rf /var/lib/apt/lists/*; \
    QT_QPA_PLATFORM=offscreen ebook-convert --version

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    ALEXANDRIA_DATA_DIR=/data \
    ALEXANDRIA_STATIC_DIR=/app/static \
    FORWARDED_ALLOW_IPS="127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16" \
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
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
