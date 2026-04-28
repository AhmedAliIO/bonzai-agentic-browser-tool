"""Action grammar + executor for the agent loop.

The LLM picks one of these actions per step (via OpenAI tool-calling). Each
action maps to a small async function that mutates the Page. Actions are
deliberately narrow — fewer foot-guns, easier to reason about safely.
"""

from __future__ import annotations

from typing import Any

from playwright.async_api import Page

from .safety import UnsafeUrlError, assert_url_allowed

# ---- Tool / function schemas (OpenAI tool-calling format) ------------------

ACTION_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "navigate",
            "description": "Open a URL in the browser. Use for the first navigation or to leave the current page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Absolute http(s) URL."},
                    "reasoning": {"type": "string"},
                },
                "required": ["url", "reasoning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Click an interactable element by its `ref` from the latest snapshot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string", "description": "Element ref like 'e3'."},
                    "reasoning": {"type": "string"},
                },
                "required": ["ref", "reasoning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type text into an input/textarea referenced by `ref`. Optionally press Enter.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string"},
                    "text": {"type": "string"},
                    "submit": {"type": "boolean", "description": "Press Enter after typing."},
                    "reasoning": {"type": "string"},
                },
                "required": ["ref", "text", "reasoning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "description": "Scroll the page. direction is 'up' or 'down'; pixels defaults to 800.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["up", "down"]},
                    "pixels": {"type": "integer"},
                    "reasoning": {"type": "string"},
                },
                "required": ["direction", "reasoning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "description": "Wait N milliseconds for the page to settle (max 5000).",
            "parameters": {
                "type": "object",
                "properties": {
                    "ms": {"type": "integer"},
                    "reasoning": {"type": "string"},
                },
                "required": ["ms", "reasoning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract",
            "description": "Save a per-page artifact (snippet/content/highlights) into the run's results. Use this when a page contains data the user wants in the final answer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "snippet": {"type": "string", "description": "Short summary (≤ 280 chars)."},
                    "content": {"type": "string", "description": "Longer extracted content (markdown ok)."},
                    "highlights": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of key bullet points.",
                    },
                    "reasoning": {"type": "string"},
                },
                "required": ["snippet", "reasoning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "done",
            "description": "Finish the task. `output` is the final natural-language answer returned to the caller.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output": {"type": "string"},
                    "reasoning": {"type": "string"},
                },
                "required": ["output", "reasoning"],
            },
        },
    },
]


def _resolve_secrets(text: str, sensitive_data: dict[str, str] | None) -> str:
    """Substitute `{{KEY}}` placeholders with their secret value."""
    if not sensitive_data or "{{" not in text:
        return text
    out = text
    for key, val in sensitive_data.items():
        out = out.replace("{{" + key + "}}", val)
    return out


async def execute(
    *,
    page: Page,
    name: str,
    args: dict[str, Any],
    request_allowed_domains: list[str] | None,
    sensitive_data: dict[str, str] | None,
) -> str:
    """Run a single action against the page. Returns a short status string for the LLM."""
    if name == "navigate":
        url = assert_url_allowed(args["url"], request_allowed_domains)
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        return f"navigated to {url}"

    if name == "click":
        ref = args["ref"]
        locator = page.locator(f"[data-iob-ref='{ref}']")
        await locator.first.click(timeout=15_000)
        return f"clicked {ref}"

    if name == "type_text":
        ref = args["ref"]
        text = _resolve_secrets(args["text"], sensitive_data)
        locator = page.locator(f"[data-iob-ref='{ref}']")
        await locator.first.fill(text, timeout=15_000)
        if args.get("submit"):
            await locator.first.press("Enter")
        return f"typed into {ref}" + (" + submitted" if args.get("submit") else "")

    if name == "scroll":
        direction = args.get("direction", "down")
        pixels = int(args.get("pixels", 800))
        delta = pixels if direction == "down" else -pixels
        await page.evaluate("(d) => window.scrollBy(0, d)", delta)
        return f"scrolled {direction} {pixels}px"

    if name == "wait":
        ms = max(0, min(int(args.get("ms", 500)), 5000))
        await page.wait_for_timeout(ms)
        return f"waited {ms}ms"

    if name == "extract":
        # Pure side-effect on the runner's result list — handled by the caller.
        return "extract recorded"

    if name == "done":
        return "done"

    raise ValueError(f"Unknown action: {name}")
