"""LiteLLM wrapper for the agent loop.

The model name + LiteLLM creds come from each /run request (so the calling
LibreChat agent's model is reused), with env-var fallbacks for local dev.
"""

from __future__ import annotations

import os
from typing import Any

import litellm

from .config import get_settings


def _patch_env(base_url: str | None, api_key: str | None) -> None:
    """LiteLLM reads env vars for routing; patch them per-call."""
    if base_url:
        os.environ["LITELLM_PROXY_API_BASE"] = base_url
        os.environ["OPENAI_API_BASE"] = base_url
    if api_key:
        os.environ["LITELLM_PROXY_API_KEY"] = api_key
        os.environ["OPENAI_API_KEY"] = api_key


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
    """Single chat completion against LiteLLM, returning the raw response."""
    settings = get_settings()
    effective_base = base_url or settings.litellm_base_url
    effective_key = api_key or settings.litellm_api_key
    _patch_env(effective_base, effective_key)

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "timeout": timeout_s,
    }
    if tools:
        kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
    if effective_base:
        kwargs["api_base"] = effective_base
    if effective_key:
        kwargs["api_key"] = effective_key
    if extra_metadata:
        # LiteLLM forwards `metadata` to the proxy, which is how iO Bonzai's
        # cost tracking attributes spend back to user/conversation.
        kwargs["metadata"] = extra_metadata

    return await litellm.acompletion(**kwargs)
