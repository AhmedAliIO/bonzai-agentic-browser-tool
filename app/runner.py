"""The browser agent loop.

Pseudocode:

    open browser → context → page
    for step in 1..max_steps:
        snap = snapshot(page)
        emit step event with screenshot
        ask LLM "what is the next action?" with tool-calling
        if action == done: break
        if action == extract: record artifact + emit result event
        else: execute action against the page

The loop is intentionally small (~one screenful). Recovery / reflection / tree
search can be layered on later if needed.
"""

from __future__ import annotations

import base64
import io
import json
import time
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page

from . import actions
from .azure_playwright import azure_browser, make_run_id
from .config import get_settings
from .dom_snapshot import render_for_llm, snapshot
from .llm import chat_completion
from .safety import UnsafeUrlError, assert_url_allowed
from .schemas import (
    CompleteEvent,
    ErrorEvent,
    ResultEvent,
    RunRequest,
    StepEvent,
)
from .streaming import EventQueue


SYSTEM_PROMPT = """You are an autonomous web-browsing agent. You receive:
  - the user's task
  - a snapshot of the current page (URL, title, interactable elements with refs, visible text)
  - optionally a screenshot

Your job: pick the single best next action by calling exactly one of the
provided tools. Keep going until the task is complete, then call `done` with
the final natural-language answer for the user.

Rules:
  - Never invent element refs. Use only refs that appear in the latest snapshot.
  - If the page changes (navigation, JS re-render), wait briefly then re-evaluate.
  - When the task says "find" or "extract", call `extract` on each relevant
    page so the result is captured for the user — even if you also call `done`
    afterwards.
  - Prefer `navigate` over typing URLs into search bars when you already know
    the destination.
  - Resolve user-provided secrets via {{PLACEHOLDER}} syntax — do not echo
    them in your reasoning or output.
  - Cap your reasoning to one short paragraph per step.
"""


async def _take_screenshot(page: Page) -> tuple[str | None, bytes | None]:
    """Returns (data_url, raw_bytes) at the configured size + quality."""
    settings = get_settings()
    try:
        png = await page.screenshot(
            type="jpeg",
            quality=settings.browser_screenshot_quality,
            full_page=False,
        )
        if not png:
            return None, None
        b64 = base64.b64encode(png).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", png
    except Exception:
        return None, None


def _build_messages(
    *,
    task: str,
    history: list[dict[str, Any]],
    snapshot_text: str,
    screenshot_data_url: str | None,
    use_vision: bool,
) -> list[dict[str, Any]]:
    """Assemble the LiteLLM messages for one step."""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"TASK:\n{task}"},
    ]
    messages.extend(history)

    if use_vision and screenshot_data_url:
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"CURRENT PAGE:\n{snapshot_text}"},
                    {"type": "image_url", "image_url": {"url": screenshot_data_url}},
                ],
            }
        )
    else:
        messages.append({"role": "user", "content": f"CURRENT PAGE:\n{snapshot_text}"})

    return messages


def _coerce_tool_call(response: Any) -> tuple[str, dict[str, Any]] | None:
    """Pull (name, arguments) from a LiteLLM/OpenAI-shaped response, or None."""
    try:
        choice = response.choices[0]
        msg = choice.message
        tool_calls = getattr(msg, "tool_calls", None) or []
        if not tool_calls:
            return None
        call = tool_calls[0]
        name = call.function.name
        raw_args = call.function.arguments or "{}"
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        return name, args
    except Exception:
        return None


async def _open_page(browser: Browser) -> tuple[BrowserContext, Page]:
    context = await browser.new_context(
        viewport={"width": 1366, "height": 800},
        user_agent=(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 iO-Bonzai/0.1"
        ),
    )
    page = await context.new_page()
    return context, page


async def run_browser_task(req: RunRequest, queue: EventQueue) -> None:
    """End-to-end run: connect → loop → emit complete/error → close queue."""
    settings = get_settings()
    started_at = time.monotonic()
    total_steps = 0
    final_output: str | None = None
    artifacts_emitted = 0

    # Hard-cap max_steps server-side.
    effective_max_steps = min(req.max_steps, settings.browser_max_steps_hard_cap)
    azure_run_id = make_run_id(req.run_id)

    try:
        # Pre-validate start_url so we fail fast before booting a browser.
        if req.start_url:
            assert_url_allowed(req.start_url, req.allowed_domains)

        async with azure_browser(azure_run_id) as browser:
            context, page = await _open_page(browser)
            try:
                if req.start_url:
                    await page.goto(req.start_url, wait_until="domcontentloaded", timeout=30_000)

                history: list[dict[str, Any]] = []

                for step_idx in range(1, effective_max_steps + 1):
                    total_steps = step_idx

                    snap = await snapshot(page)
                    snap_text = render_for_llm(snap)
                    screenshot_url, _ = await _take_screenshot(page)

                    messages = _build_messages(
                        task=req.task,
                        history=history,
                        snapshot_text=snap_text,
                        screenshot_data_url=screenshot_url,
                        use_vision=req.use_vision,
                    )

                    response = await chat_completion(
                        model=req.model,
                        messages=messages,
                        tools=actions.ACTION_TOOLS,
                        tool_choice="required",
                        base_url=req.litellm_base_url,
                        api_key=req.litellm_api_key,
                        extra_metadata={
                            "iobonzai_tool": "browser_use",
                            "iobonzai_run_id": req.run_id,
                            "iobonzai_user_id": req.user_id,
                            "iobonzai_conversation_id": req.conversation_id,
                            "iobonzai_step": step_idx,
                        },
                    )

                    parsed = _coerce_tool_call(response)
                    if parsed is None:
                        # The LLM didn't pick a tool — treat as done with whatever it said.
                        msg_obj = response.choices[0].message
                        text_out = getattr(msg_obj, "content", "") or ""
                        final_output = text_out or "Agent did not return a tool call."
                        await queue.put(
                            StepEvent(
                                step=step_idx,
                                action="done",
                                reasoning="No tool call returned by LLM.",
                                url=snap.get("url"),
                                pageTitle=snap.get("title"),
                                screenshotUrl=screenshot_url,
                            )
                        )
                        break

                    action_name, action_args = parsed
                    reasoning = action_args.pop("reasoning", None)

                    # Emit the step BEFORE executing (so the UI shows what we're about to do).
                    await queue.put(
                        StepEvent(
                            step=step_idx,
                            action=action_name,
                            reasoning=reasoning,
                            url=snap.get("url"),
                            pageTitle=snap.get("title"),
                            screenshotUrl=screenshot_url,
                        )
                    )

                    # Mirror the action into history so the LLM can see what it just did.
                    history.append(
                        {
                            "role": "assistant",
                            "content": f"[step {step_idx}] {action_name}({json.dumps(action_args, ensure_ascii=False)}) — {reasoning or ''}",
                        }
                    )

                    if action_name == "extract":
                        await queue.put(
                            ResultEvent(
                                url=snap.get("url", ""),
                                pageTitle=snap.get("title"),
                                snippet=action_args.get("snippet"),
                                content=action_args.get("content"),
                                highlights=action_args.get("highlights"),
                                screenshotUrl=screenshot_url,
                            )
                        )
                        artifacts_emitted += 1
                        history.append(
                            {"role": "user", "content": f"OK extracted (#{artifacts_emitted})."}
                        )
                        continue

                    if action_name == "done":
                        final_output = action_args.get("output") or ""
                        break

                    try:
                        status = await actions.execute(
                            page=page,
                            name=action_name,
                            args=action_args,
                            request_allowed_domains=req.allowed_domains,
                            sensitive_data=req.sensitive_data,
                        )
                        history.append({"role": "user", "content": f"OK — {status}"})
                    except UnsafeUrlError as ue:
                        await queue.put(ErrorEvent(message=f"blocked navigation: {ue}"))
                        history.append(
                            {"role": "user", "content": f"BLOCKED: {ue}. Pick a different URL."}
                        )
                    except Exception as ex:
                        await queue.put(ErrorEvent(message=f"action '{action_name}' failed: {ex}"))
                        history.append(
                            {
                                "role": "user",
                                "content": f"ERROR: {action_name} failed: {ex}. Try a different approach.",
                            }
                        )

                if final_output is None:
                    final_output = (
                        f"Reached step cap ({effective_max_steps}) without a `done` call. "
                        f"Captured {artifacts_emitted} extract(s)."
                    )
            finally:
                try:
                    await context.close()
                except Exception:
                    pass

        await queue.put(
            CompleteEvent(
                output=final_output or "",
                totalSteps=total_steps,
                durationMs=int((time.monotonic() - started_at) * 1000),
            )
        )
    except UnsafeUrlError as ue:
        await queue.put(ErrorEvent(message=f"blocked: {ue}"))
        await queue.put(
            CompleteEvent(
                output=f"Run aborted by safety policy: {ue}",
                totalSteps=total_steps,
                durationMs=int((time.monotonic() - started_at) * 1000),
            )
        )
    except Exception as ex:
        await queue.put(ErrorEvent(message=f"runner error: {ex}"))
        await queue.put(
            CompleteEvent(
                output=f"Run failed: {ex}",
                totalSteps=total_steps,
                durationMs=int((time.monotonic() - started_at) * 1000),
            )
        )
    finally:
        await queue.close()
