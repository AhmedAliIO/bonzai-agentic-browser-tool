"""Azure Playwright Workspace connection.

Mirrors the working pattern from `scripts/ioBonzai/smoke-azure-playwright.mjs`:
  - Normalises the wss URL (must end with /browsers, must use wss://).
  - Appends a per-run query string with runId / os / sourceType / api-version
    so the workspace correctly attributes browser minutes back to the run.
  - Adds the `Authorization: Bearer <ACCESS_TOKEN>` header.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import urlencode, urlparse, urlunparse

from playwright.async_api import Browser, Playwright, async_playwright

from .config import get_settings

# Pinned API version that the JS smoke test confirmed to work end-to-end.
_AZURE_API_VERSION = "2025-09-01"


def _normalise_service_url(raw: str) -> str:
    """Force `wss://` scheme + `/browsers` path suffix (idempotent)."""
    parsed = urlparse(raw)
    if parsed.scheme == "https":
        parsed = parsed._replace(scheme="wss")
    elif parsed.scheme != "wss":
        raise ValueError(
            f"PLAYWRIGHT_SERVICE_URL must be wss:// or https://, got '{parsed.scheme}://'"
        )

    path = parsed.path.rstrip("/")
    if not path.endswith("/browsers"):
        path = path + "/browsers"
    parsed = parsed._replace(path=path)
    return urlunparse(parsed)


def _build_ws_endpoint(run_id: str) -> str:
    """Compose the per-run wsEndpoint Playwright should connect to."""
    settings = get_settings()
    base = _normalise_service_url(settings.playwright_service_url)
    parsed = urlparse(base)

    qs = urlencode(
        {
            "runId": run_id,
            "os": settings.playwright_service_os,
            "sourceType": "PlaywrightWorkspacesTestRun",
            "api-version": _AZURE_API_VERSION,
        }
    )
    parsed = parsed._replace(query=qs)
    return urlunparse(parsed)


def make_run_id(run_id_hint: str | None = None) -> str:
    """Stable-ish run id forwarded as Azure `runId`. Sanitised for the query string."""
    base = (run_id_hint or "iobonzai").strip() or "iobonzai"
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in base)[:120]
    return f"{safe}-{uuid.uuid4().hex[:12]}"


@asynccontextmanager
async def azure_browser(run_id: str) -> AsyncIterator[Browser]:
    """Yield a Playwright Browser connected to the workspace; cleans up on exit."""
    settings = get_settings()
    ws_endpoint = _build_ws_endpoint(run_id)
    headers = {"Authorization": f"Bearer {settings.playwright_service_access_token}"}

    pw: Playwright | None = None
    browser: Browser | None = None
    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.connect(
            ws_endpoint,
            headers=headers,
            timeout=60_000,
        )
        yield browser
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:
                pass
