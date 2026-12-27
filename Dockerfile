# syntax=docker/dockerfile:1
ARG PYTHON_VERSION=3.12

# ---- alpine base (slim target) ----
FROM python:${PYTHON_VERSION}-alpine AS alpine-base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy
RUN apk add --no-cache ca-certificates
# uv static binaries (alpine tag provides musl-compatible build)
COPY --from=ghcr.io/astral-sh/uv:alpine /usr/local/bin/uv /usr/local/bin/uvx /bin/
WORKDIR /app

# ---- slim (core only, Alpine) ----
FROM alpine-base AS slim
COPY pyproject.toml uv.lock README.md ./
COPY threadstractormf ./threadstractormf
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"
USER 1000
ENTRYPOINT ["threadstractormf"]

# ---- debian builder (full target) ----
FROM python:${PYTHON_VERSION}-slim-bookworm AS builder
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY threadstractormf ./threadstractormf
RUN uv sync --frozen --no-dev --extra browser --extra antibot

# ---- full (Debian slim, minimal runtime) ----
FROM python:${PYTHON_VERSION}-slim-bookworm AS full
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium \
    THREADS_USE_SANDBOX=1
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        chromium \
        fonts-liberation \
        libasound2 \
        libatk-bridge2.0-0 \
        libatk1.0-0 \
        libcups2 \
        libdrm2 \
        libgbm1 \
        libnss3 \
        libxcomposite1 \
        libxdamage1 \
        libxfixes3 \
        libxkbcommon0 \
        libxrandr2 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /app /app
USER 1000
ENTRYPOINT ["threadstractormf"]
