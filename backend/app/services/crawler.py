"""Async Playwright web crawler for screenshots, DOM boxes, and agent metadata files."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from playwright.async_api import (
    TimeoutError as AsyncPlaywrightTimeoutError,
    async_playwright,
)
from playwright.sync_api import (
    TimeoutError as SyncPlaywrightTimeoutError,
    sync_playwright,
)

ViewportName = Literal["desktop", "mobile"]

VIEWPORT_CONFIGS: dict[ViewportName, dict[str, int | bool]] = {
    "desktop": {"width": 1440, "height": 900, "is_mobile": False, "has_touch": False},
    "mobile": {"width": 390, "height": 844, "is_mobile": True, "has_touch": True},
}

DEFAULT_NAVIGATION_TIMEOUT_MS = 15_000
DEFAULT_NETWORKIDLE_TIMEOUT_MS = 3_000
_USER_AGENTS: dict[ViewportName, str] = {
    "desktop": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 AgentViewBot/0.1"
    ),
    "mobile": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1 AgentViewBot/0.1"
    ),
}


@dataclass
class DOMElementBox:
    element_id: str
    tag: str
    element_type: Literal["button", "link", "input", "overlay"]
    bbox: list[int]
    role: str | None = None
    text: str = ""
    aria_label: str | None = None
    is_primary_cta: bool = False
    is_overlay: bool = False
    z_index: int = 0
    contained_element_ids: list[str] = field(default_factory=list)


@dataclass
class CrawlResult:
    url: str
    final_url: str
    viewport: ViewportName
    screenshot_bytes: bytes
    raw_html: str
    dom_elements: list[DOMElementBox] = field(default_factory=list)
    robots_txt_status: int | None = None
    robots_txt_exists: bool = False
    robots_txt_content: str | None = None
    llms_txt_status: int | None = None
    llms_txt_exists: bool = False
    llms_txt_content: str | None = None
    networkidle_timed_out: bool = False


_EXTRACT_DOM_SCRIPT = """
() => {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const CTA_TEXT = /\\b(buy|add to cart|cart|shop|checkout|sign up|signup|get started|start|try|subscribe|order|demo|pricing|continue|submit|join|book|download|learn more)\\b/i;
  const CTA_CLASS = /(cta|primary|buy|checkout|add-to-cart|hero-btn|action)/i;
  const OVERLAY_HINT = /(cookie|consent|gdpr|modal|popup|pop-up|overlay|banner|dialog|drawer|interstitial|newsletter-modal)/i;

  const isVisible = (style) => {
    if (!style || style.display === 'none' || style.visibility === 'hidden') return false;
    const opacity = parseFloat(style.opacity || '1');
    return !Number.isNaN(opacity) && opacity > 0.05;
  };

  const getZIndex = (el) => {
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      const st = window.getComputedStyle(cur);
      if (st.position !== 'static' && st.zIndex && st.zIndex !== 'auto') {
        const z = parseInt(st.zIndex, 10);
        if (!Number.isNaN(z)) return z;
      }
    }
    return 0;
  };

  const clampRect = (rect) => {
    const x1 = Math.max(0, Math.min(vw, rect.left));
    const y1 = Math.max(0, Math.min(vh, rect.top));
    const x2 = Math.max(0, Math.min(vw, rect.right));
    const y2 = Math.max(0, Math.min(vh, rect.bottom));
    const w = Math.round(x2 - x1);
    const h = Math.round(y2 - y1);
    return w > 0 && h > 0 ? [Math.round(x1), Math.round(y1), w, h] : null;
  };

  const extractText = (el) => {
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea') {
      return (el.value || el.getAttribute('placeholder') || '').trim().slice(0, 200);
    }
    return (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
  };

  const interactiveNodes = document.querySelectorAll(
    'button,a[href],input:not([type="hidden"]),select,textarea,[role="button"],[role="link"],[onclick]'
  );

  const records = [];
  const nodeToId = new Map();
  let counter = 0;

  for (const el of interactiveNodes) {
    const style = window.getComputedStyle(el);
    if (!isVisible(style)) continue;
    const bbox = clampRect(el.getBoundingClientRect());
    if (!bbox) continue;

    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase() || null;
    const inputType = (el.getAttribute('type') || '').toLowerCase();
    const text = extractText(el);
    const ariaLabel = (el.getAttribute('aria-label') || el.getAttribute('title') || '').trim() || null;
    const idAndClass = `${el.id || ''} ${typeof el.className === 'string' ? el.className : ''}`;

    const elementType =
      tag === 'a' || role === 'link'
        ? 'link'
        : tag === 'select' || tag === 'textarea' || (tag === 'input' && !['button', 'submit', 'reset'].includes(inputType))
          ? 'input'
          : 'button';

    const id = `el_${counter++}`;
    nodeToId.set(el, id);
    records.push({
      element_id: id,
      tag,
      role,
      element_type: elementType,
      text,
      aria_label: ariaLabel,
      bbox,
      is_primary_cta: elementType === 'button' || inputType === 'submit' || CTA_TEXT.test(text) || CTA_CLASS.test(idAndClass),
      is_overlay: false,
      z_index: getZIndex(el),
      contained_element_ids: []
    });
  }

  for (const el of document.querySelectorAll('*')) {
    if (el === document.documentElement || el === document.body) continue;
    const style = window.getComputedStyle(el);
    if (!isVisible(style)) continue;

    const pos = style.position;
    const role = (el.getAttribute('role') || '').toLowerCase() || null;
    const isDialog = role === 'dialog' || role === 'alertdialog' || el.getAttribute('aria-modal') === 'true';
    const idAndClass = `${el.id || ''} ${typeof el.className === 'string' ? el.className : ''}`;
    const zIndex = getZIndex(el);
    if (pos !== 'fixed' && pos !== 'sticky' && !isDialog && !(pos === 'absolute' && OVERLAY_HINT.test(idAndClass) && zIndex >= 10)) {
      continue;
    }

    const bbox = clampRect(el.getBoundingClientRect());
    if (!bbox || bbox[2] < 80 || bbox[3] < 36) continue;
    const bg = style.backgroundColor || '';
    if ((bg === 'transparent' || bg === 'rgba(0, 0, 0, 0)') && bbox[2] >= vw * 0.95 && bbox[3] >= vh * 0.95 && !isDialog) {
      continue;
    }

    const containedIds = [];
    for (const [node, nodeId] of nodeToId.entries()) {
      if (el === node || el.contains(node)) containedIds.push(nodeId);
    }

    records.push({
      element_id: `ov_${counter++}`,
      tag: el.tagName.toLowerCase(),
      role,
      element_type: 'overlay',
      text: extractText(el),
      aria_label: (el.getAttribute('aria-label') || el.getAttribute('title') || '').trim() || null,
      bbox,
      is_primary_cta: false,
      is_overlay: true,
      z_index: zIndex,
      contained_element_ids: containedIds
    });
  }

  return records;
}
"""


def _fetch_text_sync(url: str, timeout: float = 10.0) -> tuple[int | None, bool, str | None]:
    """Fetch a text file using stdlib urllib; returns (status, is_200, text)."""
    req = Request(url, headers={"User-Agent": _USER_AGENTS["desktop"]})
    try:
        with urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status == 200:
                return status, True, resp.read().decode("utf-8", errors="replace")
            return status, False, None
    except HTTPError as err:
        return err.code, False, None
    except (URLError, TimeoutError, OSError):
        return None, False, None


async def _fetch_site_files(target_url: str) -> tuple[tuple[int | None, bool, str | None], tuple[int | None, bool, str | None]]:
    parsed = urlparse(target_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        empty = (None, False, None)
        return empty, empty

    origin = f"{parsed.scheme}://{parsed.netloc}"
    return await asyncio.gather(
        asyncio.to_thread(_fetch_text_sync, f"{origin}/robots.txt"),
        asyncio.to_thread(_fetch_text_sync, f"{origin}/llms.txt"),
    )


def _crawl_sync(
    url: str,
    viewport: ViewportName,
    networkidle_timeout_ms: int,
) -> tuple[str, bytes, str, list[dict[str, Any]], bool]:
    """Run Playwright synchronously (used on Windows to stay compatible with uvicorn --reload)."""
    vp = VIEWPORT_CONFIGS[viewport]
    networkidle_timed_out = False

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                viewport={"width": int(vp["width"]), "height": int(vp["height"])},
                is_mobile=bool(vp["is_mobile"]),
                has_touch=bool(vp["has_touch"]),
                device_scale_factor=1,
                user_agent=_USER_AGENTS[viewport],
            )
            page = context.new_page()

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=DEFAULT_NAVIGATION_TIMEOUT_MS)
                page.wait_for_load_state("networkidle", timeout=networkidle_timeout_ms)
            except SyncPlaywrightTimeoutError:
                networkidle_timed_out = True

            final_url = page.url or url
            screenshot_bytes = page.screenshot(type="png", full_page=False)
            raw_html = page.content()
            raw_elements = page.evaluate(_EXTRACT_DOM_SCRIPT)
            context.close()
        finally:
            browser.close()

    return final_url, screenshot_bytes, raw_html, raw_elements, networkidle_timed_out


async def _crawl_async(
    url: str,
    viewport: ViewportName,
    networkidle_timeout_ms: int,
) -> tuple[str, bytes, str, list[dict[str, Any]], bool]:
    """Run Playwright asynchronously on non-Windows platforms."""
    vp = VIEWPORT_CONFIGS[viewport]
    networkidle_timed_out = False

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": int(vp["width"]), "height": int(vp["height"])},
                is_mobile=bool(vp["is_mobile"]),
                has_touch=bool(vp["has_touch"]),
                device_scale_factor=1,
                user_agent=_USER_AGENTS[viewport],
            )
            page = await context.new_page()

            try:
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=DEFAULT_NAVIGATION_TIMEOUT_MS,
                )
                await page.wait_for_load_state("networkidle", timeout=networkidle_timeout_ms)
            except AsyncPlaywrightTimeoutError:
                networkidle_timed_out = True

            final_url = page.url or url
            screenshot_bytes = await page.screenshot(type="png", full_page=False)
            raw_html = await page.content()
            raw_elements = await page.evaluate(_EXTRACT_DOM_SCRIPT)
            await context.close()
        finally:
            await browser.close()

    return final_url, screenshot_bytes, raw_html, raw_elements, networkidle_timed_out


async def crawl_page(
    url: str,
    viewport: ViewportName = "desktop",
    networkidle_timeout_ms: int = DEFAULT_NETWORKIDLE_TIMEOUT_MS,
) -> CrawlResult:
    """Load target URL with Playwright Chromium and collect visual + DOM artifacts."""
    if sys.platform == "win32":
        final_url, screenshot_bytes, raw_html, raw_elements, networkidle_timed_out = (
            await asyncio.to_thread(_crawl_sync, url, viewport, networkidle_timeout_ms)
        )
    else:
        final_url, screenshot_bytes, raw_html, raw_elements, networkidle_timed_out = (
            await _crawl_async(url, viewport, networkidle_timeout_ms)
        )

    (robots_status, robots_exists, robots_content), (llms_status, llms_exists, llms_content) = (
        await _fetch_site_files(final_url)
    )

    return CrawlResult(
        url=url,
        final_url=final_url,
        viewport=viewport,
        screenshot_bytes=screenshot_bytes,
        raw_html=raw_html,
        dom_elements=[DOMElementBox(**item) for item in raw_elements],
        robots_txt_status=robots_status,
        robots_txt_exists=robots_exists,
        robots_txt_content=robots_content,
        llms_txt_status=llms_status,
        llms_txt_exists=llms_exists,
        llms_txt_content=llms_content,
        networkidle_timed_out=networkidle_timed_out,
    )
