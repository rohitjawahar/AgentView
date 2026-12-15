"""Lightweight FastMCP stdio server exposing AgentView's visual & LLM-readiness auditor."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from typing import Any, Literal, cast


def _ensure_backend_on_path() -> None:
    """Add the repository's backend/ directory to sys.path when `app` is not already importable."""
    if importlib.util.find_spec("app") is not None:
        return
    backend_dir = Path(__file__).resolve().parent.parent / "backend"
    if backend_dir.is_dir():
        backend_str = str(backend_dir)
        if backend_str not in sys.path:
            sys.path.insert(0, backend_str)


_ensure_backend_on_path()

from app.services.crawler import crawl_page  # noqa: E402
from app.services.generator import generate_agent_artifacts  # noqa: E402
from app.services.scorer import score_audit  # noqa: E402
from app.services.security import (  # noqa: E402
    allow_localhost_from_env,
    frame_untrusted_content,
    sanitize_untrusted_text,
    validate_target_url,
)
from app.services.standards import analyze_standards  # noqa: E402
from app.services.vision_audit import run_vision_audit  # noqa: E402

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as exc:  # pragma: no cover - optional dependency
    FastMCP = None  # type: ignore[assignment]
    _MCP_IMPORT_ERROR: ImportError | None = exc
else:
    _MCP_IMPORT_ERROR = None

VALID_VIEWPORTS = ("desktop", "mobile")
MAX_TOP_ISSUES = 5
MAX_ISSUE_DESCRIPTION_CHARS = 100
MAX_ARTIFACT_PREVIEW_CHARS = 240

MCP_MISSING_MESSAGE = (
    "The optional 'mcp' package is required to run the AgentView MCP server. "
    "Install it with: pip install mcp (or pip install -e \".\")"
)


def _noop_ocr(_image: Any) -> list[Any]:
    """Skip EasyOCR in fast mode so easyocr/torch are never imported."""
    return []


def _truncate(text: str | None, max_chars: int) -> str:
    """Sanitize untrusted text and clamp length to keep MCP tool payloads compact."""
    cleaned = sanitize_untrusted_text(text)
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(0, max_chars - 3)].rstrip() + "..."


async def audit_url(
    url: str,
    viewport: str = "desktop",
    fast: bool = True,
) -> dict[str, Any]:
    """Audit a web page for AI vision-agent legibility and LLM comprehension.

    Returns a compact (<600 tokens) JSON-serializable summary with zero base64 image
    blobs. Extracted page artifacts are sanitized and nonce-framed as untrusted data.
    """
    if viewport not in VALID_VIEWPORTS:
        raise ValueError(f"Invalid viewport {viewport!r}; expected one of {VALID_VIEWPORTS}.")

    effective_allow_localhost = allow_localhost_from_env()
    validated_url = validate_target_url(url, allow_localhost=effective_allow_localhost)
    typed_viewport = cast(Literal["desktop", "mobile"], viewport)

    crawl_result = await crawl_page(
        url=validated_url,
        viewport=typed_viewport,
        allow_localhost=effective_allow_localhost,
    )

    vision_result = await asyncio.to_thread(
        run_vision_audit,
        crawl_result.screenshot_bytes,
        crawl_result.dom_elements,
        "fast",
        ocr_fn=_noop_ocr if fast else None,
        status_code=crawl_result.status_code,
        html=crawl_result.raw_html,
        blocked_reason=crawl_result.blocked_reason,
    )

    standards_result = analyze_standards(
        html=crawl_result.raw_html,
        url=crawl_result.final_url,
        llms_txt_exists=crawl_result.llms_txt_exists,
        llms_txt_content=crawl_result.llms_txt_content,
        robots_txt_exists=crawl_result.robots_txt_exists,
        robots_txt_status=crawl_result.robots_txt_status,
        robots_txt_content=crawl_result.robots_txt_content,
    )

    is_blocked = bool(crawl_result.blocked_reason) or any(
        issue.category == "agent_blocked" for issue in vision_result.issues
    )
    artifacts = generate_agent_artifacts(standards_result)
    scores = score_audit(
        visual_score=vision_result.visual_score,
        standards=standards_result,
        is_blocked=is_blocked,
    )

    combined_issues = list(vision_result.issues)
    if not is_blocked:
        combined_issues.extend(standards_result.consistency_issues)
    severity_order = {"P0": 0, "P1": 1, "P2": 2}
    combined_issues.sort(key=lambda issue: (severity_order.get(issue.severity, 3), issue.category))

    issue_counts: dict[str, int] = {"P0": 0, "P1": 0, "P2": 0}
    for issue in combined_issues:
        if issue.severity in issue_counts:
            issue_counts[issue.severity] += 1

    top_issues = [
        {
            "severity": issue.severity,
            "category": sanitize_untrusted_text(issue.category),
            "description": _truncate(issue.description, MAX_ISSUE_DESCRIPTION_CHARS),
            "bbox": [int(v) for v in issue.bbox[:4]],
        }
        for issue in combined_issues[:MAX_TOP_ISSUES]
    ]

    return {
        "url": _truncate(crawl_result.final_url, 512).replace("\n", " "),
        "viewport": typed_viewport,
        "overall_score": scores.overall_score,
        "visual_score": scores.visual_score,
        "comprehension_score": scores.comprehension_score,
        "blocked": is_blocked,
        "issue_counts": issue_counts,
        "top_issues": top_issues,
        "llms_txt": frame_untrusted_content(_truncate(artifacts.llms_txt, MAX_ARTIFACT_PREVIEW_CHARS)),
        "json_ld_product": frame_untrusted_content(
            _truncate(artifacts.json_ld_product, MAX_ARTIFACT_PREVIEW_CHARS)
        ),
        "markdown_mirror": frame_untrusted_content(
            _truncate(artifacts.markdown_mirror, MAX_ARTIFACT_PREVIEW_CHARS)
        ),
    }


def create_server() -> Any:
    """Create the AgentView FastMCP server instance and register its tools."""
    if FastMCP is None:
        raise ImportError(MCP_MISSING_MESSAGE) from _MCP_IMPORT_ERROR
    server = FastMCP("agentview")
    server.tool()(audit_url)
    return server


mcp = create_server() if FastMCP is not None else None


def main() -> None:
    """Configure event loop policy on Windows and run the FastMCP stdio server."""
    server = mcp if mcp is not None else create_server()
    if sys.platform == "win32" and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    server.run(transport="stdio")


if __name__ == "__main__":
    try:
        main()
    except ImportError as err:
        print(f"Error: {err}", file=sys.stderr)
        sys.exit(1)
