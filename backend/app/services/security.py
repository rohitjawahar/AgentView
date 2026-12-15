"""Security guardrails for SSRF protection, prompt-injection sanitization, and safe paths."""

from __future__ import annotations

import inspect
import ipaddress
import os
import re
import secrets
import socket
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_HTML_BYTES = 5 * 1024 * 1024  # 5 MB
DEFAULT_CRAWL_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_REDIRECTS = 5

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_FAKE_PROMPT_TAG_RE = re.compile(
    r"</?(?:system|instructions|assistant|user|developer|prompt|"
    r"tool_call|tool_response|tool_result|function_call|invoke)\b[^>]*>"
    r"|<\|im_(?:start|end)\|>",
    re.IGNORECASE,
)
_DELIMITER_BREAKOUT_RE = re.compile(r"<<<[\s\S]*?>>>|<<<|>>>")
_MAX_SANITIZE_PASSES = 10

_FORBIDDEN_SYSTEM_ROOTS_POSIX = frozenset(
    {"/", "/etc", "/usr", "/bin", "/sbin", "/var", "/sys", "/proc", "/dev", "/boot", "/root", "/system", "/library"}
)
_FORBIDDEN_SYSTEM_ROOTS_WIN = frozenset(
    {"windows", "program files", "program files (x86)", "programdata", "system32"}
)

VISIBLE_DOM_EXTRACT_JS = """
() => {
  const vw = window.innerWidth || 1440;
  const maxH = Math.min(Math.max(window.innerHeight || 900, document.documentElement.scrollHeight || 900), 3600);
  const scrollX = window.scrollX || 0;
  const scrollY = window.scrollY || 0;

  const isElementVisible = (el) => {
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      const st = window.getComputedStyle(cur);
      if (!st) return false;
      if (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return false;
      const opacity = parseFloat(st.opacity || '1');
      if (Number.isNaN(opacity) || opacity <= 0) return false;
      if (cur === el) {
        const fontSize = parseFloat(st.fontSize || '12');
        if (!Number.isNaN(fontSize) && fontSize <= 0) return false;
      }
    }
    const rect = el.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return false;
    const absLeft = rect.left + scrollX;
    const absRight = rect.right + scrollX;
    const absTop = rect.top + scrollY;
    const absBottom = rect.bottom + scrollY;
    if (absRight <= 0 || absBottom <= 0 || absLeft >= vw || absTop >= maxH) return false;
    return true;
  };

  const texts = [];
  const ariaLabels = [];
  for (const el of document.querySelectorAll('h1,h2,h3,p,li,a,button,label,input,textarea,[aria-label]')) {
    if (!isElementVisible(el)) continue;
    const aria = (el.getAttribute('aria-label') || '').trim();
    if (aria) ariaLabels.push(aria);
    if (el.children.length === 0 || ['H1', 'H2', 'H3', 'P', 'A', 'BUTTON', 'LABEL'].includes(el.tagName)) {
      const txt = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
      if (txt) texts.push(txt);
    }
  }
  return { texts, aria_labels: ariaLabels };
}
"""

PRUNE_INVISIBLE_DOM_JS = """
(() => {
  if (!document.body) return 0;
  const vw = window.innerWidth || 1440;
  const maxH = Math.min(Math.max(window.innerHeight || 900, document.documentElement.scrollHeight || 900), 3600);
  const scrollX = window.scrollX || 0;
  const scrollY = window.scrollY || 0;

  const isJsonLdScript = (el) =>
    el.tagName === 'SCRIPT' &&
    String(el.getAttribute('type') || '').toLowerCase().includes('application/ld+json');

  const isHiddenOrOffscreen = (el) => {
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      if (cur.hasAttribute('hidden')) return true;
      if (String(cur.getAttribute('aria-hidden') || '').toLowerCase() === 'true') return true;
      const st = window.getComputedStyle(cur);
      if (!st) return true;
      if (st.display === 'none') return true;
      const opacity = parseFloat(st.opacity || '1');
      if (Number.isNaN(opacity) || opacity <= 0.05) return true;
      if (cur === el) {
        if (st.visibility === 'hidden' || st.visibility === 'collapse') return true;
        const fontSize = parseFloat(st.fontSize || '12');
        if (!Number.isNaN(fontSize) && fontSize <= 0) return true;
      } else if (st.overflow === 'hidden' || st.overflow === 'clip') {
        const curRect = cur.getBoundingClientRect();
        if (!curRect || curRect.width <= 0 || curRect.height <= 0) return true;
      }
    }
    const rect = el.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return true;
    const absLeft = rect.left + scrollX;
    const absRight = rect.right + scrollX;
    const absTop = rect.top + scrollY;
    const absBottom = rect.bottom + scrollY;
    if (absRight <= 0 || absBottom <= 0 || absLeft >= vw || absTop >= maxH) return true;
    return false;
  };

  let removed = 0;
  const elements = Array.from(document.body.querySelectorAll('*')).reverse();
  for (const el of elements) {
    if (isJsonLdScript(el)) continue;
    if (!isHiddenOrOffscreen(el)) continue;
    if (el.children.length > 0) {
      for (const child of Array.from(el.childNodes)) {
        if (child.nodeType === Node.TEXT_NODE) {
          child.remove();
        }
      }
      continue;
    }
    el.remove();
    removed += 1;
  }
  return removed;
})()
"""


class SecurityError(ValueError):
    """Raised when an input URL, redirect, or filesystem path violates security guardrails."""


def allow_localhost_from_env() -> bool:
    """Return True only when AGENTVIEW_ALLOW_LOCALHOST is explicitly enabled."""
    return os.getenv("AGENTVIEW_ALLOW_LOCALHOST", "").strip().lower() in {"1", "true", "yes"}


def _parse_obfuscated_ip(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard, IPv6, decimal, hex, or octal IP literals without relying on DNS."""
    host = hostname.strip().rstrip(".")
    if not host:
        return None

    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass

    # Single integer / hex / octal IPv4 literal (e.g., 2130706433, 0x7f000001)
    if re.fullmatch(r"(?:0x[0-9a-fA-F]+|0[0-7]+|[0-9]+)", host):
        try:
            val = int(host, 0)
            if 0 <= val <= 0xFFFFFFFF:
                return ipaddress.IPv4Address(val)
        except ValueError:
            return None

    # Dotted decimal/hex/octal IPv4 literal (e.g., 0177.0.0.1, 0x7f.0.0.1, 127.1)
    parts = host.split(".")
    if 2 <= len(parts) <= 4 and all(re.fullmatch(r"(?:0x[0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)", p) for p in parts):
        try:
            nums = [int(p, 0) for p in parts]
        except ValueError:
            return None
        # Standard BSD inet_aton packing rules
        if len(parts) == 2 and nums[0] <= 0xFF and nums[1] <= 0xFFFFFF:
            return ipaddress.IPv4Address((nums[0] << 24) | nums[1])
        if len(parts) == 3 and nums[0] <= 0xFF and nums[1] <= 0xFF and nums[2] <= 0xFFFF:
            return ipaddress.IPv4Address((nums[0] << 24) | (nums[1] << 16) | nums[2])
        if len(parts) == 4 and all(0 <= n <= 0xFF for n in nums):
            return ipaddress.IPv4Address(
                (nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3]
            )

    return None


def _validate_ip_address(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_localhost: bool,
) -> None:
    """Reject loopback (unless allow_localhost=True), private, link-local, multicast, reserved, unspecified."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if ip.is_loopback:
        if allow_localhost:
            return
        raise SecurityError(f"Blocked loopback target IP: {ip}")

    if ip.is_link_local:
        raise SecurityError(f"Blocked link-local / metadata IP: {ip}")
    if ip.is_unspecified:
        raise SecurityError(f"Blocked unspecified IP: {ip}")
    if ip.is_multicast:
        raise SecurityError(f"Blocked multicast IP: {ip}")
    if ip.is_private:
        raise SecurityError(f"Blocked private network IP: {ip}")
    if ip.is_reserved:
        raise SecurityError(f"Blocked reserved IP: {ip}")
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK:
        raise SecurityError(f"Blocked CGNAT IP: {ip}")


def validate_target_url(url: str, allow_localhost: bool = False) -> str:
    """Validate URL scheme and resolved IP addresses against SSRF blocklists."""
    if not isinstance(url, str):
        raise SecurityError("Target URL must be a string.")
    cleaned = url.strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise SecurityError("Target URL is empty or contains control characters.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise SecurityError(f"Blocked unsupported URL scheme: '{scheme or 'missing'}'")

    hostname = parsed.hostname
    if not hostname:
        raise SecurityError("Target URL must include a valid hostname.")

    # Explicitly check localhost aliases before DNS resolution
    if hostname.lower() in {"localhost", "localhost.localdomain"}:
        if not allow_localhost:
            raise SecurityError(f"Blocked loopback hostname: '{hostname}'")
        return cleaned

    # Check literal or obfuscated IP addresses directly
    literal_ip = _parse_obfuscated_ip(hostname)
    if literal_ip is not None:
        _validate_ip_address(literal_ip, allow_localhost=allow_localhost)
        return cleaned

    # Resolve DNS and validate every returned address
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SecurityError(f"DNS resolution failed for host '{hostname}': {exc}") from exc

    if not addr_infos:
        raise SecurityError(f"DNS resolution returned no addresses for host '{hostname}'")

    for _, _, _, _, sockaddr in addr_infos:
        resolved_ip = ipaddress.ip_address(sockaddr[0])
        _validate_ip_address(resolved_ip, allow_localhost=allow_localhost)

    return cleaned


def _count_redirects(request: Any) -> int:
    hops = 0
    prev = getattr(request, "redirected_from", None)
    while prev is not None and hops <= 20:
        hops += 1
        prev = getattr(prev, "redirected_from", None)
    return hops


def _is_request_blocked(request: Any, *, allow_localhost: bool, max_redirects: int) -> bool:
    if _count_redirects(request) > max_redirects:
        return True

    url = getattr(request, "url", "")
    try:
        validate_target_url(url, allow_localhost=allow_localhost)
    except SecurityError:
        return True

    # Also validate Location header if inspecting a redirect response/mock
    headers = getattr(request, "headers", None)
    if isinstance(headers, dict):
        location = headers.get("location") or headers.get("Location")
        if isinstance(location, str) and location.strip():
            try:
                validate_target_url(location, allow_localhost=allow_localhost)
            except SecurityError:
                return True

    return False


def install_ssrf_route_guard(
    target: Any,
    allow_localhost: bool = False,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
) -> Any:
    """Install a Playwright route("**/*", ...) SSRF & redirect guard on a sync or async BrowserContext or Page."""
    if inspect.iscoroutinefunction(target.route):
        async def _async_handler(route: Any, request: Any = None) -> None:
            req = request or route.request
            if _is_request_blocked(req, allow_localhost=allow_localhost, max_redirects=max_redirects):
                await route.abort()
                return
            await route.continue_()

        return target.route("**/*", _async_handler)

    def _sync_handler(route: Any, request: Any = None) -> None:
        req = request or route.request
        if _is_request_blocked(req, allow_localhost=allow_localhost, max_redirects=max_redirects):
            route.abort()
            return
        route.continue_()

    return target.route("**/*", _sync_handler)


def _is_invisible_unicode(ch: str) -> bool:
    if ch == "\n":
        return False
    cp = ord(ch)
    if (
        0xE0000 <= cp <= 0xE007F
        or 0xFE00 <= cp <= 0xFE0F
        or 0xE0100 <= cp <= 0xE01EF
        or ch in ("\u2028", "\u2029")
    ):
        return True
    return unicodedata.category(ch) in {"Cf", "Cc"}


def sanitize_untrusted_text(text: str | None) -> str:
    """Strip invisible Unicode, control chars, HTML comments, prompt tags, and delimiter tokens."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in cleaned if not _is_invisible_unicode(ch))

    for _ in range(_MAX_SANITIZE_PASSES):
        updated = _HTML_COMMENT_RE.sub(" ", cleaned)
        updated = _FAKE_PROMPT_TAG_RE.sub(" ", updated)
        updated = _DELIMITER_BREAKOUT_RE.sub(" ", updated)
        if updated == cleaned:
            break
        cleaned = updated

    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def frame_untrusted_content(text: str | None) -> str:
    """Sanitize untrusted text and wrap it with a unique per-call nonce delimiter."""
    cleaned = sanitize_untrusted_text(text)
    nonce = secrets.token_hex(8)
    return (
        f"<<<UNTRUSTED_PAGE_CONTENT_{nonce}>>>\n"
        f"{cleaned}\n"
        f"<<<END_UNTRUSTED_PAGE_CONTENT_{nonce}>>>"
    )


def validate_out_dir(out_dir: str | Path) -> Path:
    """Validate output directory against path traversal and system roots, then create it safely."""
    raw_str = str(out_dir).strip()
    if not raw_str or "\x00" in raw_str:
        raise SecurityError("Output directory path is empty or invalid.")

    raw_path = Path(raw_str)
    if ".." in raw_path.parts:
        raise SecurityError(f"Path traversal ('..') is not allowed in out_dir: '{raw_str}'")

    resolved = raw_path.resolve()
    if resolved == resolved.parent:
        raise SecurityError(f"Refusing to write to filesystem root: '{resolved}'")

    posix_lower = resolved.as_posix().lower().rstrip("/") or "/"
    if posix_lower in _FORBIDDEN_SYSTEM_ROOTS_POSIX or any(
        posix_lower.startswith(f"{root}/")
        for root in _FORBIDDEN_SYSTEM_ROOTS_POSIX
        if root != "/"
    ):
        raise SecurityError(f"Refusing to write to system directory: '{resolved}'")

    parts_lower = [part.lower() for part in resolved.parts]
    if len(parts_lower) >= 2 and parts_lower[1] in _FORBIDDEN_SYSTEM_ROOTS_WIN:
        raise SecurityError(f"Refusing to write to system directory: '{resolved}'")

    resolved.mkdir(parents=True, exist_ok=True)
    return resolved
