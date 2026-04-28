"""DOM snapshotting for the agent loop.

Returns a compact, LLM-friendly representation of the current page:
  - URL + title
  - Visible interactable elements with stable refs (`e1`, `e2`, ...)
  - The first ~N visible text blocks (capped, for context)

The agent emits actions referencing the `ref` IDs, and `actions.execute` looks
them up via the same JS to do the actual interaction. Refs are valid only for
the page snapshot they came from.
"""

from __future__ import annotations

from typing import Any

from playwright.async_api import Page

# Browser-side script that walks the DOM, picks interactable elements, tags
# them with `data-iob-ref`, and returns a JSON summary. Kept inline so the
# whole module is self-contained.
_SNAPSHOT_JS = r"""
(maxElements) => {
  const INTERACTIVE = new Set([
    'A','BUTTON','INPUT','SELECT','TEXTAREA','SUMMARY','OPTION','LABEL'
  ]);
  const INTERACTIVE_ROLES = new Set([
    'button','link','checkbox','radio','menuitem','option','switch','tab',
    'textbox','combobox','searchbox','slider','spinbutton'
  ]);

  // Strip any prior tags so refs don't leak across snapshots.
  for (const el of document.querySelectorAll('[data-iob-ref]')) {
    el.removeAttribute('data-iob-ref');
  }

  function isVisible(el) {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 1 || rect.height <= 1) return false;
    const style = window.getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') return false;
    return true;
  }

  function trim(text, max) {
    if (!text) return '';
    text = String(text).replace(/\s+/g, ' ').trim();
    return text.length > max ? text.slice(0, max - 1) + '…' : text;
  }

  function describe(el) {
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const aria = el.getAttribute('aria-label') || '';
    const placeholder = el.getAttribute('placeholder') || '';
    const name = el.getAttribute('name') || '';
    const value = (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT')
      ? trim(el.value, 80) : '';
    const text = trim(el.innerText || el.textContent || '', 120);
    return { tag, role, aria, placeholder, name, value, text,
             type: el.getAttribute('type') || '',
             href: el.getAttribute('href') || '' };
  }

  const candidates = [];
  const all = document.querySelectorAll('*');
  for (const el of all) {
    if (!isVisible(el)) continue;
    const role = (el.getAttribute('role') || '').toLowerCase();
    const tabIndex = el.getAttribute('tabindex');
    const isInteractive = INTERACTIVE.has(el.tagName)
      || INTERACTIVE_ROLES.has(role)
      || el.hasAttribute('onclick')
      || (tabIndex !== null && parseInt(tabIndex, 10) >= 0);
    if (!isInteractive) continue;
    candidates.push(el);
    if (candidates.length >= maxElements) break;
  }

  const elements = candidates.map((el, idx) => {
    const ref = 'e' + (idx + 1);
    el.setAttribute('data-iob-ref', ref);
    return Object.assign({ ref }, describe(el));
  });

  // Capture top-of-page text content for context.
  const bodyText = trim(document.body ? document.body.innerText : '', 4000);

  return {
    url: location.href,
    title: document.title || '',
    bodyText: bodyText,
    elements: elements,
  };
}
"""


async def snapshot(page: Page, *, max_elements: int = 80) -> dict[str, Any]:
    """Run the snapshot script in-page and return the parsed result."""
    return await page.evaluate(_SNAPSHOT_JS, max_elements)


def render_for_llm(snap: dict[str, Any]) -> str:
    """Format a snapshot into a compact string the LLM can reason over."""
    lines: list[str] = []
    lines.append(f"URL: {snap.get('url', '')}")
    lines.append(f"TITLE: {snap.get('title', '')}")
    lines.append("")
    lines.append("INTERACTABLE ELEMENTS (use the `ref` to act on them):")
    for el in snap.get("elements", []):
        ref = el.get("ref", "?")
        tag = el.get("tag", "")
        label_parts = [
            el.get("aria") or "",
            el.get("text") or "",
            el.get("placeholder") or "",
            el.get("name") or "",
            el.get("value") or "",
        ]
        label = " | ".join(p for p in label_parts if p) or "(no label)"
        extras = []
        if el.get("type"):
            extras.append(f"type={el['type']}")
        if el.get("role"):
            extras.append(f"role={el['role']}")
        if el.get("href"):
            extras.append(f"href={el['href'][:80]}")
        extra_str = f" [{' '.join(extras)}]" if extras else ""
        lines.append(f"  {ref}  <{tag}>{extra_str}  {label}")
    lines.append("")
    lines.append("VISIBLE TEXT (truncated):")
    lines.append(snap.get("bodyText", "")[:2000])
    return "\n".join(lines)
