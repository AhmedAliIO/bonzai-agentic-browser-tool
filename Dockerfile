# iO Bonzai - browser service
# Multi-stage build: install Python deps + Playwright deps in a slim runtime.
# We do NOT install Chromium binaries inside this container — the actual
# browser runs on Azure Playwright Workspaces. We only need the Playwright
# Python client to make a remote `connect()` call.

FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# System deps for httpx (SSL), litellm (some optional native bits) and Playwright client.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

# IMPORTANT: we deliberately do NOT run `playwright install chromium`.
# All browsers live on Azure Playwright Workspaces; running browsers locally
# would defeat the architecture and bloat the image by ~400MB.

COPY app ./app

# Non-root user
RUN useradd --create-home --shell /bin/bash --uid 1000 iobonzai \
    && chown -R iobonzai:iobonzai /app
USER iobonzai

EXPOSE 8088

# Health probe target lives at /healthz. Container-level HEALTHCHECK kept off
# so Container Apps / k8s can manage it via their own probes.

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8088", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
