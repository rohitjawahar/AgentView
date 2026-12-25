"""Playwright web crawler with full-page scroll capture, live frames, and bot-block detection."""

from __future__ import annotations

import asyncio
import base64
import math
import struct
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import cv2
import numpy as np
from bs4 import BeautifulSoup
from playwright.async_api import (
    TimeoutError as AsyncPlaywrightTimeoutError,
    async_playwright,
)
from playwright.sync_api import (
    TimeoutError as SyncPlaywrightTimeoutError,
    sync_playwright,
)

from app.schemas import VisualIssue
from app.services.security import (
    DEFAULT_CRAWL_TIMEOUT_SECONDS,
    DEFAULT_MAX_REDIRECTS,
    MAX_HTML_BYTES,
    PRUNE_INVISIBLE_DOM_JS,
    SecurityError,
    allow_localhost_from_env,
    install_ssrf_route_guard,
    sanitize_untrusted_text,
    validate_target_url,
)

ViewportName = Literal["desktop", "mobile"]
ProgressCallback = Callable[[dict[str, Any]], None]

VIEWPORT_CONFIGS: dict[ViewportName, dict[str, int | bool]] = {
    "desktop": {"width": 1440, "height": 900, "is_mobile": False, "has_touch": False},
    "mobile": {"width": 390, "height": 844, "is_mobile": False, "has_touch": True},
}

DEFAULT_NAVIGATION_TIMEOUT_MS = 15_000
DEFAULT_NETWORKIDLE_TIMEOUT_MS = 3_000
DEFAULT_CRAWL_TIMEOUT_MS = int(DEFAULT_CRAWL_TIMEOUT_SECONDS * 1000)
MAX_FULL_PAGE_HEIGHT = 3600
SCROLL_STEP_DELAY_MS = 250
CLS_SETTLE_WAIT_MS = 300
CLS_GOOD_THRESHOLD = 0.10
CLS_POOR_THRESHOLD = 0.25

BLOCKED_HTTP_STATUSES = frozenset({403, 429, 503})
BOT_BLOCK_SIGNATURES: tuple[str, ...] = (
    "access denied",
    "you don't have permission",
    "just a moment...",
    "attention required",
    "errors.edgesuite.net",
    "verify you are human",
)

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
    has_accessible_label: bool = False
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
    status_code: int | None = None
    blocked_reason: str | None = None
    dom_elements: list[DOMElementBox] = field(default_factory=list)
    robots_txt_status: int | None = None
    robots_txt_exists: bool = False
    robots_txt_content: str | None = None
    llms_txt_status: int | None = None
    llms_txt_exists: bool = False
    llms_txt_content: str | None = None
    networkidle_timed_out: bool = False
    cls: float | None = None
    a11y_result: dict[str, Any] | None = None


def _normalize_cls(raw_value: Any) -> float | None:
    """Convert raw JS CLS value to a finite non-negative float rounded to 4 decimals, or None."""
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        return None
    value = float(raw_value)
    if not math.isfinite(value) or value < 0:
        return None
    return round(value, 4)


def classify_cls(
    cls_value: float | None,
) -> Literal["good", "needs-improvement", "poor"] | None:
    """Classify a CLS value using Core Web Vitals thresholds."""
    if cls_value is None or isinstance(cls_value, bool):
        return None
    value = float(cls_value)
    if not math.isfinite(value):
        return None
    if value <= CLS_GOOD_THRESHOLD:
        return "good"
    if value <= CLS_POOR_THRESHOLD:
        return "needs-improvement"
    return "poor"


def build_cls_issue(cls_value: float | None) -> VisualIssue | None:
    """Build at most one informational layout_shift VisualIssue for elevated CLS (> 0.10)."""
    rating = classify_cls(cls_value)
    if rating is None or rating == "good":
        return None
    assert cls_value is not None
    value = float(cls_value)
    if rating == "poor":
        return VisualIssue(
            severity="P1",
            category="layout_shift",
            description=(
                f"Cumulative Layout Shift (CLS) is {value:.3f} (poor; threshold <= 0.10). "
                "Significant unexpected layout shifts during page load can misalign click targets for vision-based agents."
            ),
            bbox=[0, 0, 0, 0],
        )
    return VisualIssue(
        severity="P2",
        category="layout_shift",
        description=(
            f"Cumulative Layout Shift (CLS) is {value:.3f} (needs-improvement; threshold <= 0.10). "
            "Moderate unexpected layout shifts during page load may affect click target stability for vision-based agents."
        ),
        bbox=[0, 0, 0, 0],
    )


def detect_bot_block(status_code: int | None, html: str | None = None) -> str | None:
    """Detect WAF / bot-block responses via HTTP status code or block-page signatures."""
    if status_code in BLOCKED_HTTP_STATUSES:
        return f"HTTP {status_code} response blocked automated browser access"

    if not html:
        return None

    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for noise in soup(["script", "style", "noscript"]):
        noise.decompose()
    body_text = soup.get_text(" ", strip=True)[:4000]
    haystack = f"{title} {body_text}".lower()

    for signature in BOT_BLOCK_SIGNATURES:
        if signature in haystack:
            return f"WAF/bot-block page signature matched ('{signature}')"

    return None


def _crop_png_height(png_bytes: bytes, max_height: int = MAX_FULL_PAGE_HEIGHT) -> bytes:
    """Crop PNG screenshot height to max_height only when it exceeds the cap."""
    if len(png_bytes) >= 24 and png_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        _, height = struct.unpack(">II", png_bytes[16:24])
        if height <= max_height:
            return png_bytes

    img = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape[0] <= max_height:
        return png_bytes

    ok, encoded = cv2.imencode(".png", img[:max_height, :])
    return encoded.tobytes() if ok else png_bytes


def _cap_html_size(html: str, max_bytes: int = MAX_HTML_BYTES) -> str:
    encoded = html.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return html
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _emit_progress(on_progress: ProgressCallback | None, payload: dict[str, Any]) -> None:
    if on_progress is not None:
        on_progress(payload)


_CLS_INIT_SCRIPT = """
(() => {
  window.__agentview_cls = null;
  try {
    if (
      typeof PerformanceObserver === 'undefined' ||
      !Array.isArray(PerformanceObserver.supportedEntryTypes) ||
      !PerformanceObserver.supportedEntryTypes.includes('layout-shift')
    ) {
      return;
    }
    window.__agentview_cls = 0;
    const recordEntries = (entries) => {
      for (const entry of entries) {
        if (!entry.hadRecentInput && typeof entry.value === 'number' && Number.isFinite(entry.value)) {
          window.__agentview_cls += entry.value;
        }
      }
    };
    const observer = new PerformanceObserver((list) => {
      recordEntries(list.getEntries());
    });
    observer.observe({ type: 'layout-shift', buffered: true });
    window.__agentview_read_cls = () => {
      try {
        recordEntries(observer.takeRecords());
      } catch (_err) {}
      return window.__agentview_cls;
    };
  } catch (_err) {
    window.__agentview_cls = null;
  }
})();
"""

_READ_CLS_SCRIPT = """
() => {
  if (typeof window.__agentview_read_cls === 'function') {
    return window.__agentview_read_cls();
  }
  return window.__agentview_cls;
}
"""


_EXTRACT_DOM_SCRIPT = """
(maxHeight) => {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const scrollX = window.scrollX || 0;
  const scrollY = window.scrollY || 0;
  const docHeight = Math.min(Math.max(vh, document.documentElement.scrollHeight || vh), maxHeight || 3600);
  const CTA_TEXT = /\\b(buy|add to cart|cart|shop|checkout|sign up|signup|get started|start|try|subscribe|order|demo|pricing|continue|submit|join|book|download|learn more)\\b/i;
  const CTA_CLASS = /(cta|primary|buy|checkout|add-to-cart|hero-btn|action)/i;
  const OVERLAY_HINT = /(cookie|consent|gdpr|modal|popup|pop-up|overlay|banner|dialog|drawer|interstitial|newsletter-modal)/i;

  const isVisible = (el, style) => {
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      const st = cur === el && style ? style : window.getComputedStyle(cur);
      if (!st || st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return false;
      const opacity = parseFloat(st.opacity || '1');
      if (Number.isNaN(opacity) || opacity <= 0.05) return false;
    }
    return true;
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

  const clampRect = (rect, isFixed) => {
    const ox = isFixed ? 0 : scrollX;
    const oy = isFixed ? 0 : scrollY;
    const x1 = Math.max(0, Math.min(vw, rect.left + ox));
    const y1 = Math.max(0, Math.min(docHeight, rect.top + oy));
    const x2 = Math.max(0, Math.min(vw, rect.right + ox));
    const y2 = Math.max(0, Math.min(docHeight, rect.bottom + oy));
    const w = Math.round(x2 - x1);
    const h = Math.round(y2 - y1);
    return w > 0 && h > 0 ? [Math.round(x1), Math.round(y1), w, h] : null;
  };

  const extractText = (el) => {
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea') {
      return (el.value || el.getAttribute('placeholder') || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
    }
    return (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
  };

  const extractVisibleNodeText = (root, skipControls) => {
    if (!root || !isVisible(root)) return '';
    const parts = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (!parent || !isVisible(parent)) continue;
      if (parent.closest('script,style,noscript,template')) continue;
      if (skipControls && parent.closest('input,select,textarea')) continue;
      const st = window.getComputedStyle(parent);
      const fs = parseFloat((st && st.fontSize) || '12');
      if (!Number.isNaN(fs) && fs <= 0) continue;
      const txt = (node.nodeValue || '').replace(/\\s+/g, ' ').trim();
      if (txt) parts.push(txt);
    }
    return parts.join(' ').replace(/\\s+/g, ' ').trim();
  };

  const resolveLabelledBy = (el) => {
    const raw = (el.getAttribute('aria-labelledby') || '').trim();
    if (!raw) return '';
    const parts = [];
    for (const id of raw.split(/\\s+/)) {
      if (!id) continue;
      const ref = document.getElementById(id);
      if (!ref) continue;
      const txt = extractVisibleNodeText(ref, false);
      if (txt) parts.push(txt);
    }
    return parts.join(' ').replace(/\\s+/g, ' ').trim().slice(0, 200);
  };

  const resolveAssociatedLabel = (el) => {
    const labels = new Set();
    if (el.labels && el.labels.length) {
      for (const lbl of el.labels) labels.add(lbl);
    }
    if (el.id && typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
      try {
        for (const lbl of document.querySelectorAll(`label[for="${CSS.escape(el.id)}"]`)) {
          labels.add(lbl);
        }
      } catch (_err) {}
    }
    const wrapping = el.closest('label');
    if (wrapping) labels.add(wrapping);
    const parts = [];
    for (const lbl of labels) {
      const txt = extractVisibleNodeText(lbl, true);
      if (txt) parts.push(txt);
    }
    return parts.join(' ').replace(/\\s+/g, ' ').trim().slice(0, 200);
  };

  const interactiveNodes = document.querySelectorAll(
    'button,a[href],input:not([type="hidden"]),select,textarea,[role="button"],[role="link"],[onclick]'
  );

  const records = [];
  const nodeToId = new Map();
  let counter = 0;

  for (const el of interactiveNodes) {
    const style = window.getComputedStyle(el);
    if (!isVisible(el, style)) continue;
    const fontSize = parseFloat(style.fontSize || '12');
    const bbox = clampRect(el.getBoundingClientRect(), style.position === 'fixed');
    if (!bbox) continue;

    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase() || null;
    const inputType = (el.getAttribute('type') || '').toLowerCase();
    const text = !Number.isNaN(fontSize) && fontSize <= 0 ? '' : extractText(el);
    const ariaLabel = (el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
    const labelledBy = resolveLabelledBy(el);
    const associatedLabel = (tag === 'input' || tag === 'select' || tag === 'textarea')
      ? resolveAssociatedLabel(el)
      : '';
    const resolvedAriaLabel = (ariaLabel || labelledBy || associatedLabel).slice(0, 200) || null;
    const hasAccessibleLabel = Boolean(ariaLabel || associatedLabel || labelledBy);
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
      aria_label: resolvedAriaLabel,
      has_accessible_label: hasAccessibleLabel,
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
    if (!isVisible(el, style)) continue;

    const pos = style.position;
    const role = (el.getAttribute('role') || '').toLowerCase() || null;
    const isDialog = role === 'dialog' || role === 'alertdialog' || el.getAttribute('aria-modal') === 'true';
    const idAndClass = `${el.id || ''} ${typeof el.className === 'string' ? el.className : ''}`;
    const zIndex = getZIndex(el);
    if (pos !== 'fixed' && pos !== 'sticky' && !isDialog && !(pos === 'absolute' && OVERLAY_HINT.test(idAndClass) && zIndex >= 10)) {
      continue;
    }

    const bbox = clampRect(el.getBoundingClientRect(), pos === 'fixed');
    if (!bbox || bbox[2] < 80 || bbox[3] < 36) continue;
    const bg = style.backgroundColor || '';
    if ((bg === 'transparent' || bg === 'rgba(0, 0, 0, 0)') && bbox[2] >= vw * 0.95 && bbox[3] >= vh * 0.95 && !isDialog) {
      continue;
    }

    const containedIds = [];
    for (const [node, nodeId] of nodeToId.entries()) {
      if (el === node || el.contains(node)) containedIds.push(nodeId);
    }

    const overlayAriaLabel = (el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().slice(0, 200) || null;
    records.push({
      element_id: `ov_${counter++}`,
      tag: el.tagName.toLowerCase(),
      role,
      element_type: 'overlay',
      text: extractText(el),
      aria_label: overlayAriaLabel,
      has_accessible_label: Boolean(overlayAriaLabel),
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


class _SSRFSafeRedirectHandler(HTTPRedirectHandler):
    """HTTPRedirectHandler that caps redirect hops and validates every target URL."""

    def __init__(
        self,
        *,
        allow_localhost: bool,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
    ) -> None:
        self.allow_localhost = allow_localhost
        self.max_redirects = max_redirects
        self.max_redirections = max_redirects
        self._hops = 0

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        self._hops += 1
        if self._hops > self.max_redirects:
            if fp is not None:
                try:
                    fp.close()
                except Exception:
                    pass
            raise URLError(f"Too many redirects (>{self.max_redirects})")

        resolved_url = urljoin(req.full_url, newurl)
        try:
            validated_url = validate_target_url(resolved_url, allow_localhost=self.allow_localhost)
        except SecurityError as exc:
            if fp is not None:
                try:
                    fp.close()
                except Exception:
                    pass
            raise URLError(f"Blocked redirect target: {exc}") from exc

        return super().redirect_request(req, fp, code, msg, headers, validated_url)


def _fetch_text_sync(
    url: str,
    allow_localhost: bool,
    timeout: float = 10.0,
) -> tuple[int | None, bool, str | None]:
    """Fetch an SSRF-validated text file using stdlib urllib; returns (status, is_200, text)."""
    try:
        validated_url = validate_target_url(url, allow_localhost=allow_localhost)
    except ValueError:
        return None, False, None

    opener = build_opener(
        _SSRFSafeRedirectHandler(
            allow_localhost=allow_localhost,
            max_redirects=DEFAULT_MAX_REDIRECTS,
        )
    )
    req = Request(validated_url, headers={"User-Agent": _USER_AGENTS["desktop"]})
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status == 200:
                return status, True, resp.read(1_048_576).decode("utf-8", errors="replace")
            return status, False, None
    except HTTPError as err:
        return err.code, False, None
    except (URLError, SecurityError, TimeoutError, OSError):
        return None, False, None


async def _fetch_site_files(
    target_url: str,
    allow_localhost: bool,
) -> tuple[tuple[int | None, bool, str | None], tuple[int | None, bool, str | None]]:
    parsed = urlparse(target_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        empty = (None, False, None)
        return empty, empty

    origin = f"{parsed.scheme}://{parsed.netloc}"
    return await asyncio.gather(
        asyncio.to_thread(_fetch_text_sync, f"{origin}/robots.txt", allow_localhost),
        asyncio.to_thread(_fetch_text_sync, f"{origin}/llms.txt", allow_localhost),
    )


def _scroll_positions(total_height: int, viewport_height: int) -> list[int]:
    capped = min(max(total_height, viewport_height), MAX_FULL_PAGE_HEIGHT)
    max_y = max(0, capped - viewport_height)
    if max_y <= 0:
        return []
    positions = list(range(viewport_height, max_y, viewport_height))
    if not positions or positions[-1] != max_y:
        positions.append(max_y)
    return positions


def _crawl_sync(
    url: str,
    viewport: ViewportName,
    networkidle_timeout_ms: int,
    on_progress: ProgressCallback | None,
    allow_localhost: bool,
    include_a11y: bool = False,
) -> tuple[
    str,
    int | None,
    bytes,
    str,
    list[dict[str, Any]],
    bool,
    float | None,
    dict[str, Any] | None,
]:
    """Run Playwright synchronously (used on Windows for uvicorn --reload compatibility)."""
    vp = VIEWPORT_CONFIGS[viewport]
    vp_h = int(vp["height"])
    networkidle_timed_out = False
    status_code: int | None = None
    cls_value: float | None = None
    a11y_result: dict[str, Any] | None = None

    _emit_progress(on_progress, {"stage": "loading", "percent": 10, "message": f"Launching browser for {url}..."})

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                viewport={"width": int(vp["width"]), "height": vp_h},
                is_mobile=bool(vp["is_mobile"]),
                has_touch=bool(vp["has_touch"]),
                device_scale_factor=1,
                user_agent=_USER_AGENTS[viewport],
                service_workers="block",
            )
            install_ssrf_route_guard(context, allow_localhost=allow_localhost)
            page = context.new_page()
            page.set_default_timeout(DEFAULT_CRAWL_TIMEOUT_MS)
            page.add_init_script(_CLS_INIT_SCRIPT)

            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=DEFAULT_NAVIGATION_TIMEOUT_MS)
                status_code = response.status if response is not None else None
                page.wait_for_load_state("networkidle", timeout=networkidle_timeout_ms)
            except SyncPlaywrightTimeoutError:
                networkidle_timed_out = True

            validate_target_url(page.url or url, allow_localhost=allow_localhost)

            if status_code not in BLOCKED_HTTP_STATUSES:
                page.wait_for_timeout(CLS_SETTLE_WAIT_MS)
                try:
                    cls_value = _normalize_cls(page.evaluate(_READ_CLS_SCRIPT))
                except Exception:
                    cls_value = None

            if on_progress is not None:
                first_jpeg = page.screenshot(type="jpeg", quality=60, full_page=False)
                _emit_progress(
                    on_progress,
                    {
                        "stage": "scrolling",
                        "percent": 25,
                        "scroll_y": 0,
                        "message": "Page loaded — scanning above-the-fold view...",
                        "frame_base64": base64.b64encode(first_jpeg).decode("ascii"),
                    },
                )

            if status_code not in BLOCKED_HTTP_STATUSES:
                total_height = int(page.evaluate("() => document.documentElement.scrollHeight || window.innerHeight"))
                steps = _scroll_positions(total_height, vp_h)
                for idx, y in enumerate(steps, start=1):
                    page.evaluate("y => window.scrollTo(0, y)", y)
                    page.wait_for_timeout(SCROLL_STEP_DELAY_MS)
                    if on_progress is not None:
                        frame_jpeg = page.screenshot(type="jpeg", quality=60, full_page=False)
                        pct = 25 + int(40 * idx / max(1, len(steps)))
                        _emit_progress(
                            on_progress,
                            {
                                "stage": "scrolling",
                                "percent": pct,
                                "scroll_y": y,
                                "message": f"Scrolling page ({y}px / {min(total_height, MAX_FULL_PAGE_HEIGHT)}px)...",
                                "frame_base64": base64.b64encode(frame_jpeg).decode("ascii"),
                            },
                        )
                if steps:
                    page.evaluate("() => window.scrollTo(0, 0)")

            final_url = validate_target_url(page.url or url, allow_localhost=allow_localhost)
            raw_png = page.screenshot(type="png", full_page=True)
            screenshot_bytes = _crop_png_height(raw_png, MAX_FULL_PAGE_HEIGHT)
            raw_elements = page.evaluate(_EXTRACT_DOM_SCRIPT, MAX_FULL_PAGE_HEIGHT)
            if include_a11y and status_code not in BLOCKED_HTTP_STATUSES:
                from app.services.a11y_audit import run_a11y_audit_sync

                a11y_result = run_a11y_audit_sync(page)
            page.evaluate(PRUNE_INVISIBLE_DOM_JS)
            raw_html = _cap_html_size(page.content())
            context.close()
        finally:
            browser.close()

    return (
        final_url,
        status_code,
        screenshot_bytes,
        raw_html,
        raw_elements,
        networkidle_timed_out,
        cls_value,
        a11y_result,
    )


async def _crawl_async(
    url: str,
    viewport: ViewportName,
    networkidle_timeout_ms: int,
    on_progress: ProgressCallback | None,
    allow_localhost: bool,
    include_a11y: bool = False,
) -> tuple[
    str,
    int | None,
    bytes,
    str,
    list[dict[str, Any]],
    bool,
    float | None,
    dict[str, Any] | None,
]:
    """Run Playwright asynchronously on non-Windows platforms."""
    vp = VIEWPORT_CONFIGS[viewport]
    vp_h = int(vp["height"])
    networkidle_timed_out = False
    status_code: int | None = None
    cls_value: float | None = None
    a11y_result: dict[str, Any] | None = None

    _emit_progress(on_progress, {"stage": "loading", "percent": 10, "message": f"Launching browser for {url}..."})

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": int(vp["width"]), "height": vp_h},
                is_mobile=bool(vp["is_mobile"]),
                has_touch=bool(vp["has_touch"]),
                device_scale_factor=1,
                user_agent=_USER_AGENTS[viewport],
                service_workers="block",
            )
            await install_ssrf_route_guard(context, allow_localhost=allow_localhost)
            page = await context.new_page()
            page.set_default_timeout(DEFAULT_CRAWL_TIMEOUT_MS)
            await page.add_init_script(_CLS_INIT_SCRIPT)

            try:
                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=DEFAULT_NAVIGATION_TIMEOUT_MS,
                )
                status_code = response.status if response is not None else None
                await page.wait_for_load_state("networkidle", timeout=networkidle_timeout_ms)
            except AsyncPlaywrightTimeoutError:
                networkidle_timed_out = True

            validate_target_url(page.url or url, allow_localhost=allow_localhost)

            if status_code not in BLOCKED_HTTP_STATUSES:
                await page.wait_for_timeout(CLS_SETTLE_WAIT_MS)
                try:
                    cls_value = _normalize_cls(await page.evaluate(_READ_CLS_SCRIPT))
                except Exception:
                    cls_value = None

            if on_progress is not None:
                first_jpeg = await page.screenshot(type="jpeg", quality=60, full_page=False)
                _emit_progress(
                    on_progress,
                    {
                        "stage": "scrolling",
                        "percent": 25,
                        "scroll_y": 0,
                        "message": "Page loaded — scanning above-the-fold view...",
                        "frame_base64": base64.b64encode(first_jpeg).decode("ascii"),
                    },
                )

            if status_code not in BLOCKED_HTTP_STATUSES:
                total_height = int(
                    await page.evaluate("() => document.documentElement.scrollHeight || window.innerHeight")
                )
                steps = _scroll_positions(total_height, vp_h)
                for idx, y in enumerate(steps, start=1):
                    await page.evaluate("y => window.scrollTo(0, y)", y)
                    await page.wait_for_timeout(SCROLL_STEP_DELAY_MS)
                    if on_progress is not None:
                        frame_jpeg = await page.screenshot(type="jpeg", quality=60, full_page=False)
                        pct = 25 + int(40 * idx / max(1, len(steps)))
                        _emit_progress(
                            on_progress,
                            {
                                "stage": "scrolling",
                                "percent": pct,
                                "scroll_y": y,
                                "message": f"Scrolling page ({y}px / {min(total_height, MAX_FULL_PAGE_HEIGHT)}px)...",
                                "frame_base64": base64.b64encode(frame_jpeg).decode("ascii"),
                            },
                        )
                if steps:
                    await page.evaluate("() => window.scrollTo(0, 0)")

            final_url = validate_target_url(page.url or url, allow_localhost=allow_localhost)
            raw_png = await page.screenshot(type="png", full_page=True)
            screenshot_bytes = _crop_png_height(raw_png, MAX_FULL_PAGE_HEIGHT)
            raw_elements = await page.evaluate(_EXTRACT_DOM_SCRIPT, MAX_FULL_PAGE_HEIGHT)
            if include_a11y and status_code not in BLOCKED_HTTP_STATUSES:
                from app.services.a11y_audit import run_a11y_audit_async

                a11y_result = await run_a11y_audit_async(page)
            await page.evaluate(PRUNE_INVISIBLE_DOM_JS)
            raw_html = _cap_html_size(await page.content())
            await context.close()
        finally:
            await browser.close()

    return (
        final_url,
        status_code,
        screenshot_bytes,
        raw_html,
        raw_elements,
        networkidle_timed_out,
        cls_value,
        a11y_result,
    )


async def crawl_page(
    url: str,
    viewport: ViewportName = "desktop",
    networkidle_timeout_ms: int = DEFAULT_NETWORKIDLE_TIMEOUT_MS,
    on_progress: ProgressCallback | None = None,
    allow_localhost: bool | None = None,
    include_a11y: bool = False,
) -> CrawlResult:
    """Load target URL with Playwright Chromium and collect visual + DOM artifacts."""
    effective_allow_localhost = (
        allow_localhost_from_env() if allow_localhost is None else allow_localhost
    )
    validated_url = validate_target_url(url, allow_localhost=effective_allow_localhost)

    if sys.platform == "win32":
        crawl_coro = asyncio.to_thread(
            _crawl_sync,
            validated_url,
            viewport,
            networkidle_timeout_ms,
            on_progress,
            effective_allow_localhost,
            include_a11y,
        )
    else:
        crawl_coro = _crawl_async(
            validated_url,
            viewport,
            networkidle_timeout_ms,
            on_progress,
            effective_allow_localhost,
            include_a11y,
        )

    (
        final_url,
        status_code,
        screenshot_bytes,
        raw_html,
        raw_elements,
        networkidle_timed_out,
        cls_value,
        a11y_result,
    ) = await asyncio.wait_for(crawl_coro, timeout=DEFAULT_CRAWL_TIMEOUT_SECONDS)

    sanitized_elements: list[DOMElementBox] = []
    for item in raw_elements:
        sanitized_text = " ".join(sanitize_untrusted_text(item.get("text", "")).splitlines()).strip()[:200]
        sanitized_aria = (
            " ".join(sanitize_untrusted_text(item.get("aria_label")).splitlines()).strip()[:200]
            or None
        )
        has_accessible_label = bool(item.get("has_accessible_label", False)) and bool(sanitized_aria)
        sanitized_elements.append(
            DOMElementBox(
                **{
                    **item,
                    "text": sanitized_text,
                    "aria_label": sanitized_aria,
                    "has_accessible_label": has_accessible_label,
                }
            )
        )

    blocked_reason = detect_bot_block(status_code, raw_html)
    (robots_status, robots_exists, robots_content), (llms_status, llms_exists, llms_content) = (
        await _fetch_site_files(final_url, allow_localhost=effective_allow_localhost)
    )

    safe_final_url = sanitize_untrusted_text(final_url).replace("\n", "") or validated_url
    return CrawlResult(
        url=validated_url,
        final_url=safe_final_url,
        viewport=viewport,
        screenshot_bytes=screenshot_bytes,
        raw_html=raw_html,
        status_code=status_code,
        blocked_reason=blocked_reason,
        dom_elements=sanitized_elements,
        robots_txt_status=robots_status,
        robots_txt_exists=robots_exists,
        robots_txt_content=robots_content,
        llms_txt_status=llms_status,
        llms_txt_exists=llms_exists,
        llms_txt_content=llms_content,
        networkidle_timed_out=networkidle_timed_out,
        cls=cls_value,
        a11y_result=a11y_result,
    )
