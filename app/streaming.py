"""SSE serialization helpers shared by main.py and runner.py."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

import orjson
from pydantic import BaseModel


def sse_encode(payload: BaseModel | dict) -> bytes:
    """Encode a single SSE frame: `data: {json}\\n\\n`."""
    if isinstance(payload, BaseModel):
        body = payload.model_dump(by_alias=True, exclude_none=True)
    else:
        body = payload
    return b"data: " + orjson.dumps(body) + b"\n\n"


class EventQueue:
    """A bounded async queue used by the runner to push SSE frames."""

    _SENTINEL: object = object()

    def __init__(self, maxsize: int = 256) -> None:
        self._q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)

    async def put(self, payload: BaseModel | dict) -> None:
        await self._q.put(payload)

    async def close(self) -> None:
        await self._q.put(self._SENTINEL)

    async def stream(self) -> AsyncIterator[bytes]:
        """Async-iterate over encoded SSE frames until close() is called."""
        while True:
            item = await self._q.get()
            if item is self._SENTINEL:
                return
            yield sse_encode(item)
