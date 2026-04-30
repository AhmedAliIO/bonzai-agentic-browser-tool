"""LiteLLM wrapper for the agent loop.

The model name + LiteLLM creds come from each /run request (so the calling
LibreChat agent's model is reused), with env-var fallbacks for local dev.
"""

from __future__ import annotations

from typing import Any

import litellm

from .config import get_settings


async def chat_completion(
    *,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = "auto",
    base_url: str | None = None,
    api_key: str | None = None,
    extra_metadata: dict[str, Any] | None = None,
    timeout_s: int = 60,
) -> Any:
    """Single chat completion against LiteLLM, returning the raw response.

    `api_base` / `api_key` are passed as kwargs (not env vars) so concurrent
    requests with different LiteLLM creds don't clobber each other.
    """
    settings = get_settings()

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "timeout": timeout_s,
        "api_base": base_url or settings.litellm_base_url,
        "api_key": api_key or settings.litellm_api_key,
    }
    if tools:
        kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
    if extra_metadata:
        # LiteLLM forwards `metadata` to the proxy, which is how iO Bonzai's
        # cost tracking attributes spend back to user/conversation.
        kwargs["metadata"] = extra_metadata

    return await litellm.acompletion(**kwargs)
