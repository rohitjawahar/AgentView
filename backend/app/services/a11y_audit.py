"""Offline axe-core accessibility auditing on an already-loaded Playwright page."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.services.security import sanitize_untrusted_text

MAX_VIOLATIONS = 25
MAX_SELECTORS_PER_VIOLATION = 5
MAX_ID_LEN = 100
MAX_DESCRIPTION_LEN = 200
MAX_HELP_URL_LEN = 300
MAX_SELECTOR_LEN = 150

_ALLOWED_IMPACTS = frozenset({"critical", "serious", "moderate", "minor"})
_ALLOWED_HELP_URL_SCHEMES = frozenset({"http", "https"})
_FORBIDDEN_HELP_URL_CHARS = frozenset({"<", ">", '"', "'"})
_MAX_SANITIZE_PASSES = 5

_SCRIPT_TAG_RE = re.compile(
    r"<script\b[^>]*>[\s\S]*?</script>|</?script\b[^>]*>",
    re.IGNORECASE,
)

_RUN_AXE_JS = """
async () => {
  if (typeof window.axe === 'undefined' || typeof window.axe.run !== 'function') {
    throw new Error('axe-core failed to initialize');
  }
  return await window.axe.run(document, {
    resultTypes: ['violations', 'passes'],
    preload: false,
  });
}
"""


def _resolve_axe_script_path() -> Path:
    """Return the local bundled axe.min.js path from axe-playwright-python."""
    import axe_playwright_python

    axe_path = Path(axe_playwright_python.__file__).resolve().parent / "axe.min.js"
    if not axe_path.is_file():
        raise FileNotFoundError("Bundled axe.min.js is missing from axe_playwright_python.")
    return axe_path


def _sanitize_single_line(text: Any, max_len: int) -> str:
    """Sanitize untrusted text, strip script tags via fixpoint loop, collapse to one line, and cap length."""
    if text is None:
        return ""
    cleaned = sanitize_untrusted_text(str(text))
    for _ in range(_MAX_SANITIZE_PASSES):
        updated = _SCRIPT_TAG_RE.sub(" ", cleaned)
        updated = sanitize_untrusted_text(updated)
        if updated == cleaned:
            break
        cleaned = updated
    single_line = " ".join(cleaned.split())
    if len(single_line) <= max_len:
        return single_line
    return single_line[:max_len].rstrip()


def _sanitize_impact(raw_impact: Any) -> str:
    cleaned = _sanitize_single_line(raw_impact, 32).lower()
    if cleaned in _ALLOWED_IMPACTS:
        return cleaned
    return "unknown"


def _sanitize_help_url(raw_url: Any) -> str | None:
    """Validate and sanitize an informational http(s) help URL without ever fetching it."""
    if not isinstance(raw_url, str):
        return None
    if any(ch in _FORBIDDEN_HELP_URL_CHARS for ch in raw_url):
        return None
    cleaned = _sanitize_single_line(raw_url, MAX_HELP_URL_LEN)
    if (
        not cleaned
        or any(ch.isspace() for ch in cleaned)
        or any(ch in _FORBIDDEN_HELP_URL_CHARS for ch in cleaned)
    ):
        return None
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_HELP_URL_SCHEMES or not parsed.netloc:
        return None
    return cleaned


def _flatten_target(target: Any) -> str:
    """Flatten an axe-core node target (string or nested frame/shadow list) into a selector string."""
    if isinstance(target, str):
        return target
    if isinstance(target, list):
        parts: list[str] = []
        for item in target:
            if isinstance(item, list):
                nested = " >> ".join(str(sub) for sub in item if sub is not None)
                if nested:
                    parts.append(nested)
            elif item is not None:
                parts.append(str(item))
        return " >> ".join(parts)
    return ""


def _extract_selectors(violation: dict[str, Any]) -> list[str]:
    selectors: list[str] = []
    raw_nodes = violation.get("nodes")
    if isinstance(raw_nodes, list):
        for node in raw_nodes:
            if not isinstance(node, dict):
                continue
            cleaned = _sanitize_single_line(_flatten_target(node.get("target")), MAX_SELECTOR_LEN)
            if cleaned:
                selectors.append(cleaned)
                if len(selectors) >= MAX_SELECTORS_PER_VIOLATION:
                    break
        return selectors

    raw_selectors = violation.get("selectors")
    if isinstance(raw_selectors, list):
        for item in raw_selectors:
            cleaned = _sanitize_single_line(_flatten_target(item), MAX_SELECTOR_LEN)
            if cleaned:
                selectors.append(cleaned)
                if len(selectors) >= MAX_SELECTORS_PER_VIOLATION:
                    break
    return selectors


def _error_result(message: str) -> dict[str, Any]:
    return {
        "total_violations": 0,
        "passes_count": 0,
        "violations": [],
        "error": _sanitize_single_line(message, MAX_DESCRIPTION_LEN) or "axe-core audit failed",
    }


def _safe_error_message(exc: BaseException) -> str:
    """Map runtime exceptions to short generic messages that never expose local paths."""
    if isinstance(exc, (ImportError, ModuleNotFoundError, FileNotFoundError)):
        return "axe-core package unavailable"
    if isinstance(exc, TimeoutError):
        return "axe-core audit timed out"
    msg = str(exc).lower()
    if "timeout" in msg or "timed out" in msg:
        return "axe-core audit timed out"
    if (
        "content security policy" in msg
        or "csp" in msg
        or "refused to execute" in msg
        or "failed to initialize" in msg
    ):
        return "axe-core blocked by page CSP or script policy"
    return "axe-core audit failed"


def format_axe_results(raw_results: dict[str, Any]) -> dict[str, Any]:
    """Normalize, cap, and sanitize raw axe.run() output into a compact JSON-safe dict."""
    if not isinstance(raw_results, dict):
        return _error_result("axe-core returned invalid results")

    raw_violations = raw_results.get("violations")
    valid_violations = (
        [item for item in raw_violations if isinstance(item, dict)]
        if isinstance(raw_violations, list)
        else []
    )

    raw_passes = raw_results.get("passes")
    if isinstance(raw_passes, list):
        passes_count = len(raw_passes)
    elif isinstance(raw_passes, int) and not isinstance(raw_passes, bool):
        passes_count = max(0, raw_passes)
    else:
        passes_count = 0

    formatted_violations: list[dict[str, Any]] = []
    for violation in valid_violations[:MAX_VIOLATIONS]:
        rule_id = _sanitize_single_line(violation.get("id"), MAX_ID_LEN) or "unknown"
        impact = _sanitize_impact(violation.get("impact"))
        description = _sanitize_single_line(
            violation.get("description") or violation.get("help") or "",
            MAX_DESCRIPTION_LEN,
        )
        raw_help_url = violation.get("helpUrl")
        if raw_help_url is None:
            raw_help_url = violation.get("help_url")
        help_url = _sanitize_help_url(raw_help_url)
        selectors = _extract_selectors(violation)

        formatted_violations.append(
            {
                "id": rule_id,
                "impact": impact,
                "description": description,
                "help_url": help_url,
                "selectors": selectors,
            }
        )

    return {
        "total_violations": len(valid_violations),
        "passes_count": passes_count,
        "violations": formatted_violations,
        "error": None,
    }


def run_a11y_audit_sync(page: Any) -> dict[str, Any]:
    """Inject local bundled axe.min.js and execute axe.run() on a sync Playwright page."""
    try:
        axe_js_path = _resolve_axe_script_path()
        page.add_script_tag(path=str(axe_js_path))
        raw_results = page.evaluate(_RUN_AXE_JS)
        return format_axe_results(raw_results)
    except Exception as exc:
        return _error_result(_safe_error_message(exc))


async def run_a11y_audit_async(page: Any) -> dict[str, Any]:
    """Inject local bundled axe.min.js and execute axe.run() on an async Playwright page."""
    try:
        axe_js_path = _resolve_axe_script_path()
        await page.add_script_tag(path=str(axe_js_path))
        raw_results = await page.evaluate(_RUN_AXE_JS)
        return format_axe_results(raw_results)
    except Exception as exc:
        return _error_result(_safe_error_message(exc))
