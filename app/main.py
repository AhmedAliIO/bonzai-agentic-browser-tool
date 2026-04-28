"""FastAPI entrypoint for the iO Bonzai browser service."""

from __future__ import annotations

import asyncio
import logging

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from .auth import require_service_key
from .config import get_settings
from .runner import run_browser_task
from .schemas import RunRequest
from .streaming import EventQueue

settings = get_settings()
logging.basicConfig(level=settings.log_level.upper())
logger = logging.getLogger("iobonzai.browser")

app = FastAPI(
    title="iO Bonzai - Agentic Browser Service",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/healthz")
async def healthz() -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "version": app.version,
            "playwright_service_url_configured": bool(settings.playwright_service_url),
            "playwright_service_os": settings.playwright_service_os,
            "litellm_default_base_url_configured": bool(settings.litellm_base_url),
        }
    )


@app.post("/run", dependencies=[Depends(require_service_key)])
async def run(req: RunRequest) -> StreamingResponse:
    """Stream the agent's steps + result back as Server-Sent Events."""
    if not (req.litellm_base_url or settings.litellm_base_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No litellm_base_url provided in request and none configured server-side.",
        )
    if not (req.litellm_api_key or settings.litellm_api_key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No litellm_api_key provided in request and none configured server-side.",
        )

    queue = EventQueue()

    async def _runner_with_timeout() -> None:
        try:
            await asyncio.wait_for(
                run_browser_task(req, queue),
                timeout=settings.browser_run_timeout_s,
            )
        except asyncio.TimeoutError:
            logger.warning("run_id=%s timed out after %ss", req.run_id, settings.browser_run_timeout_s)
            # The runner already closes the queue on success/error, but a hard
            # timeout cancels its task before it can. Make sure the stream
            # terminates cleanly.
            await queue.close()
        except Exception:
            logger.exception("run_id=%s crashed", req.run_id)
            await queue.close()

    asyncio.create_task(_runner_with_timeout())

    return StreamingResponse(
        queue.stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
