"""Shared-secret auth between the LibreChat Node side and this service."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, status

from .config import get_settings

_HEADER = "x-io-service-key"


async def require_service_key(
    x_io_service_key: str | None = Header(default=None, alias="X-IO-Service-Key"),
) -> None:
    """Constant-time compare of the shared secret. Raises 401 on mismatch."""
    expected = get_settings().bonzai_agentic_browser_tool_key
    if not x_io_service_key or not hmac.compare_digest(x_io_service_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Missing or invalid {_HEADER} header.",
        )
