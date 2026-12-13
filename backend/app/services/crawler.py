"""Async Playwright web crawler for capturing screenshots, DOM metadata, and agent files."""

from __future__ import annotations

import asyncio
from typing import Literal
from urllib.parse import urlparse

import httpx
from playwright.async_api import (
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)
from pydantic import BaseModel, ConfigDict, Field

ViewportName = Literal["desktop", "mobile"]

VIEWPORT_CONFIGS: dict[ViewportName, dict[str, int | bool]] = {
    "desktop": {
        "width": 1440,
        "height": 900,
        "is_mobile": False,
        "has_touch": False,
        "device_scale_factor": 1,
    },
    "mobile": {
        "width": 390,
        "height": 844,
        "is_mobile": True,
        "has_touch": True,
        "device_scale_factor": 1,
    },
}

DEFAULT_NETWORKIDLE_TIMEOUT_MS = 15_000
DEFAULT_NAVIGATION_TIMEOUT_MS = 15_000
DEFAULT_USER_AGENT_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 AgentViewBot/0.1"
)
DEFAULT_USER_AGENT_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1 AgentViewBot/0.1"
)


class DOMElementBox(BaseModel):
    """Interactive DOM element or overlay with its viewport-relative bounding box."""

    element_id: str = Field(..., description="Unique per-crawl identifier for this DOM node.")
    tag: str = Field(..., description="Lowercase HTML tag name.")
    role: str | None = Field(default=None, description="ARIA role attribute if present.")
    element_type: Literal["button", "link", "input", "overlay"] = Field(
        ...,
        description="Normalized element classification.",
    )
    text: str = Field(default="", description="Visible inner text, input value, or placeholder.")
    aria_label: str | None = Field(
        default=None,
        description="Accessible label from aria-label or title attribute.",
    )
    bbox: list[int] = Field(
        ...,
        min_length=4,
        max_length=4,
        description="Viewport-clamped bounding box [x, y, width, height] in pixels.",
    )
    is_primary_cta: bool = Field(
        default=False,
        description="True when the element is a primary call-to-action or button.",
    )
    is_overlay: bool = Field(
        default=False,
        description="True when the element is a fixed/sticky banner, modal, or dialog overlay.",
    )
    z_index: int = Field(
        default=0,
        description="Effective stacking z-index resolved up the ancestor chain.",
    )
    contained_element_ids: list[str] = Field(
        default_factory=list,
        description="IDs of extracted interactive elements that are DOM descendants of this node.",
    )


class CrawlResult(BaseModel):
    """Complete output of crawling a page with Playwright."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    url: str
    final_url: str
    viewport: ViewportName
    viewport_width: int
    viewport_height: int
    screenshot_bytes: bytes
    raw_html: str
    dom_elements: list[DOMElementBox] = Field(default_factory=list)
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

  const CTA_KEYWORDS = /\\b(buy|add to cart|cart|shop|checkout|sign up|signup|get started|start|try|subscribe|order|demo|pricing|continue|submit|join|book|download|learn more)\\b/i;
  const CTA_CLASS_HINTS = /(cta|primary|buy|checkout|add-to-cart|hero-btn|action)/i;
  const OVERLAY_HINTS = /(cookie|consent|gdpr|modal|popup|pop-up|overlay|banner|dialog|drawer|interstitial|newsletter-modal)/i;

  function isVisible(el, style) {
    if (!style) return false;
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const opacity = parseFloat(style.opacity || '1');
    if (Number.isNaN(opacity) || opacity <= 0.05) return false;
    return true;
  }

  function getEffectiveZIndex(el) {
    let curr = el;
    let best = 0;
    while (curr && curr !== document.documentElement) {
      const st = window.getComputedStyle(curr);
      if (st.position !== 'static' && st.zIndex && st.zIndex !== 'auto') {
        const parsed = parseInt(st.zIndex, 10);
        if (!Number.isNaN(parsed)) {
          best = parsed;
          break;
        }
      }
      curr = curr.parentElement;
    }
    return best;
  }

  function clampRect(rect) {
    const x1 = Math.max(0, Math.min(vw, rect.left));
    const y1 = Math.max(0, Math.min(vh, rect.top));
    const x2 = Math.max(0, Math.min(vw, rect.right));
    const y2 = Math.max(0, Math.min(vh, rect.bottom));
    const w = Math.round(x2 - x1);
    const h = Math.round(y2 - y1);
    if (w <= 0 || h <= 0) return null;
    return [Math.round(x1), Math.round(y1), w, h];
  }

  function extractText(el) {
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea') {
      return (el.value || el.getAttribute('placeholder') || '').trim().slice(0, 200);
    }
    return (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
  }

  const interactiveSelector = [
    'button',
    'a[href]',
    'input:not([type="hidden"])',
    'select',
    'textarea',
    '[role="button"]',
    '[role="link"]',
    '[onclick]'
  ].join(',');

  const interactiveSet = new Set(document.querySelectorAll(interactiveSelector));

  const overlayCandidates = new Set();
  const allElements = document.querySelectorAll('*');
  for (const el of allElements) {
    if (el === document.documentElement || el === document.body) continue;
    const style = window.getComputedStyle(el);
    if (!isVisible(el, style)) continue;

    const pos = style.position;
    const role = (el.getAttribute('role') || '').toLowerCase();
    const ariaModal = el.getAttribute('aria-modal') === 'true';
    const idAndClass = `${el.id || ''} ${typeof el.className === 'string' ? el.className : ''}`;
    const isFixedOrSticky = pos === 'fixed' || pos === 'sticky';
    const isDialog = role === 'dialog' || role === 'alertdialog' || ariaModal;
    const isAbsoluteOverlay = pos === 'absolute' && OVERLAY_HINTS.test(idAndClass) && getEffectiveZIndex(el) >= 10;

    if (!isFixedOrSticky && !isDialog && !isAbsoluteOverlay) continue;

    const rect = el.getBoundingClientRect();
    const clamped = clampRect(rect);
    if (!clamped) continue;

    const [, , w, h] = clamped;
    // Ignore tiny badges/anchors; overlays must cover meaningful screen area
    if (w < 80 || h < 36) continue;
    // Ignore pure transparent full-screen wrappers unless they are actual dialogs/backdrops
    const bg = style.backgroundColor || '';
    const isTransparentBg = bg === 'transparent' || bg === 'rgba(0, 0, 0, 0)';
    if (isTransparentBg && w >= vw * 0.95 && h >= vh * 0.95 && !isDialog) continue;

    overlayCandidates.add(el);
  }

  // Build unified element list with DOM node references to compute containment
  const records = [];
  const nodeToId = new Map();
  let counter = 0;

  for (const el of interactiveSet) {
    const style = window.getComputedStyle(el);
    if (!isVisible(el, style)) continue;
    const rect = el.getBoundingClientRect();
    const clamped = clampRect(rect);
    if (!clamped) continue;

    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase() || null;
    const inputType = (el.getAttribute('type') || '').toLowerCase();
    const text = extractText(el);
    const ariaLabel = (el.getAttribute('aria-label') || el.getAttribute('title') || '').trim() || null;
    const idAndClass = `${el.id || ''} ${typeof el.className === 'string' ? el.className : ''}`;

    let elementType = 'button';
    if (tag === 'a' || role === 'link') {
      elementType = 'link';
    } else if (
      tag === 'select' ||
      tag === 'textarea' ||
      (tag === 'input' && !['button', 'submit', 'reset'].includes(inputType))
    ) {
      elementType = 'input';
    } else {
      elementType = 'button';
    }

    const isPrimaryCta =
      elementType === 'button' ||
      inputType === 'submit' ||
      CTA_KEYWORDS.test(text) ||
      CTA_CLASS_HINTS.test(idAndClass);

    const id = `el_${counter++}`;
    nodeToId.set(el, id);
    records.push({
      node: el,
      data: {
        element_id: id,
        tag,
        role,
        element_type: elementType,
        text,
        aria_label: ariaLabel,
        bbox: clamped,
        is_primary_cta: isPrimaryCta,
        is_overlay: false,
        z_index: getEffectiveZIndex(el),
        contained_element_ids: []
      }
    });
  }

  for (const el of overlayCandidates) {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    const clamped = clampRect(rect);
    if (!clamped) continue;

    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase() || null;
    const text = extractText(el);
    const ariaLabel = (el.getAttribute('aria-label') || el.getAttribute('title') || '').trim() || null;

    const containedIds = [];
    for (const [interactiveNode, interactiveId] of nodeToId.entries()) {
      if (el === interactiveNode || el.contains(interactiveNode)) {
        containedIds.push(interactiveId);
      }
    }

    const id = `ov_${counter++}`;
    records.push({
      node: el,
      data: {
        element_id: id,
        tag,
        role,
        element_type: 'overlay',
        text,
        aria_label: ariaLabel,
        bbox: clamped,
        is_primary_cta: false,
        is_overlay: true,
        z_index: getEffectiveZIndex(el),
        contained_element_ids: containedIds
      }
    });
  }

  return records.map((r) => r.data);
}
"""


async def _fetch_aux_text_file(
    client: httpx.AsyncClient,
    url: str,
) -> tuple[int | None, bool, str | None]:
    """Fetch an auxiliary text resource such as /robots.txt or /llms.txt."""
    try:
        response = await client.get(url)
        exists = response.status_code == 200
        content = response.text if exists else None
        return response.status_code, exists, content
    except httpx.HTTPError:
        return None, False, None


async def fetch_site_metadata_files(
    target_url: str,
    timeout_seconds: float = 10.0,
) -> dict[str, int | bool | str | None]:
    """Check /robots.txt and /llms.txt at the origin of target_url."""
    parsed = urlparse(target_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {
            "robots_txt_status": None,
            "robots_txt_exists": False,
            "robots_txt_content": None,
            "llms_txt_status": None,
            "llms_txt_exists": False,
            "llms_txt_content": None,
        }

    origin = f"{parsed.scheme}://{parsed.netloc}"
    headers = {"User-Agent": DEFAULT_USER_AGENT_DESKTOP}

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=timeout_seconds,
        headers=headers,
    ) as client:
        robots_res, llms_res = await asyncio.gather(
            _fetch_aux_text_file(client, f"{origin}/robots.txt"),
            _fetch_aux_text_file(client, f"{origin}/llms.txt"),
        )

    return {
        "robots_txt_status": robots_res[0],
        "robots_txt_exists": robots_res[1],
        "robots_txt_content": robots_res[2],
        "llms_txt_status": llms_res[0],
        "llms_txt_exists": llms_res[1],
        "llms_txt_content": llms_res[2],
    }


async def crawl_page(
    url: str,
    viewport: ViewportName = "desktop",
    networkidle_timeout_ms: int = DEFAULT_NETWORKIDLE_TIMEOUT_MS,
) -> CrawlResult:
    """Load target URL with async Playwright Chromium and collect visual + DOM artifacts.

    Args:
        url: Target URL to crawl.
        viewport: Either "desktop" (1440x900) or "mobile" (390x844).
        networkidle_timeout_ms: Maximum wait time for networkidle before fallback.

    Returns:
        CrawlResult containing full-viewport PNG bytes, interactive/overlay DOM boxes,
        raw HTML, and /robots.txt + /llms.txt availability metadata.
    """
    vp_cfg = VIEWPORT_CONFIGS[viewport]
    width = int(vp_cfg["width"])
    height = int(vp_cfg["height"])
    user_agent = (
        DEFAULT_USER_AGENT_MOBILE if viewport == "mobile" else DEFAULT_USER_AGENT_DESKTOP
    )

    networkidle_timed_out = False

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": width, "height": height},
                is_mobile=bool(vp_cfg["is_mobile"]),
                has_touch=bool(vp_cfg["has_touch"]),
                device_scale_factor=int(vp_cfg["device_scale_factor"]),
                user_agent=user_agent,
            )
            page = await context.new_page()

            try:
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=DEFAULT_NAVIGATION_TIMEOUT_MS,
                )
            except PlaywrightTimeoutError:
                # Allow partially rendered pages to still be audited.
                networkidle_timed_out = True

            if not networkidle_timed_out:
                try:
                    await page.wait_for_load_state(
                        "networkidle",
                        timeout=networkidle_timeout_ms,
                    )
                except PlaywrightTimeoutError:
                    networkidle_timed_out = True

            final_url = page.url or url
            screenshot_bytes = await page.screenshot(type="png", full_page=False)
            raw_html = await page.content()
            raw_elements = await page.evaluate(_EXTRACT_DOM_SCRIPT)
            await context.close()
        finally:
            await browser.close()

    dom_elements = [DOMElementBox.model_validate(item) for item in raw_elements]
    aux_meta = await fetch_site_metadata_files(final_url)

    return CrawlResult(
        url=url,
        final_url=final_url,
        viewport=viewport,
        viewport_width=width,
        viewport_height=height,
        screenshot_bytes=screenshot_bytes,
        raw_html=raw_html,
        dom_elements=dom_elements,
        robots_txt_status=aux_meta["robots_txt_status"],  # type: ignore[arg-type]
        robots_txt_exists=bool(aux_meta["robots_txt_exists"]),
        robots_txt_content=aux_meta["robots_txt_content"],  # type: ignore[arg-type]
        llms_txt_status=aux_meta["llms_txt_status"],  # type: ignore[arg-type]
        llms_txt_exists=bool(aux_meta["llms_txt_exists"]),
        llms_txt_content=aux_meta["llms_txt_content"],  # type: ignore[arg-type]
        networkidle_timed_out=networkidle_timed_out,
    )
