"""Headless CLI for AgentView visual legibility and LLM comprehension audits."""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import sys
from pathlib import Path
from typing import Any, Literal, Sequence

from PIL import Image, ImageDraw, ImageFont

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"


def _ensure_backend_importable() -> None:
    """Ensure `backend/` is on sys.path when `app` is not installed as a top-level package."""
    try:
        import app  # noqa: F401
        return
    except ImportError:
        pass
    backend_str = str(_BACKEND_DIR)
    if _BACKEND_DIR.is_dir() and backend_str not in sys.path:
        sys.path.insert(0, backend_str)


_ensure_backend_importable()

from app.schemas import VisualIssue  # noqa: E402
from app.services.crawler import (  # noqa: E402
    DOMElementBox,
    ProgressCallback,
    ViewportName,
    build_cls_issue,
    classify_cls,
    crawl_page,
)
from app.services.generator import generate_agent_artifacts  # noqa: E402
from app.services.scorer import score_audit  # noqa: E402
from app.services.security import (  # noqa: E402
    SecurityError,
    frame_untrusted_content,
    sanitize_untrusted_text,
    validate_out_dir,
    validate_target_url,
)
from app.services.standards import analyze_standards  # noqa: E402
from app.services.vision_audit import (  # noqa: E402
    OCRCallable,
    OCRRegion,
    clamp_bbox,
    run_vision_audit,
)

OutputFormat = Literal["json", "markdown"]

EXIT_OK = 0
EXIT_VALIDATION_ERROR = 2
EXIT_CRAWL_OR_BLOCKED_ERROR = 3

DEFAULT_OUT_DIR = "./.agentview-out"

SEVERITY_COLORS_RGB: dict[Literal["P0", "P1", "P2"], tuple[int, int, int]] = {
    "P0": (239, 48, 48),   # Red
    "P1": (245, 158, 11),  # Amber
    "P2": (59, 130, 246),  # Blue
}

_SUMMARY_MAX_ISSUES = 5
_SUMMARY_DESC_LIMIT = 120
_SUMMARY_TITLE_LIMIT = 120


def _configure_windows_runtime() -> None:
    """Configure Windows Proactor event loop and UTF-8 stdio streams safely."""
    if sys.platform != "win32":
        return
    policy_cls = getattr(asyncio, "WindowsProactorEventLoopPolicy", None)
    if policy_cls is not None:
        asyncio.set_event_loop_policy(policy_cls())
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _sanitize_single_line(text: str | None) -> str:
    """Sanitize untrusted text and collapse newlines/whitespace into a single line."""
    cleaned = sanitize_untrusted_text(text)
    return " ".join(cleaned.split())


def _truncate(text: str, limit: int) -> str:
    cleaned = sanitize_untrusted_text(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _build_dom_text_ocr_fn(dom_elements: Sequence[DOMElementBox]) -> OCRCallable:
    """Return a zero-EasyOCR fallback using visible DOM element text boxes."""

    def _dom_text_regions(image_bgr: Any) -> list[OCRRegion]:
        img_h, img_w = image_bgr.shape[:2]
        regions: list[OCRRegion] = []
        for el in dom_elements:
            if el.is_overlay or el.element_type == "overlay":
                continue
            text = (el.text or "").strip()
            if not text:
                continue
            clamped = clamp_bbox(el.bbox, img_w, img_h)
            if clamped is not None:
                regions.append(OCRRegion(text=text, confidence=1.0, bbox=clamped))
        return regions

    return _dom_text_regions


def _annotate_screenshot_pillow(
    screenshot_bytes: bytes,
    issues: Sequence[VisualIssue],
) -> bytes:
    """Draw color-coded P0/P1/P2 bounding boxes onto a PNG screenshot using Pillow."""
    with Image.open(io.BytesIO(screenshot_bytes)) as raw_img:
        base = raw_img.convert("RGBA")

    img_w, img_h = base.size
    overlay = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    draw_order = {"P2": 0, "P1": 1, "P0": 2}
    ordered_issues = sorted(issues, key=lambda i: draw_order[i.severity])

    clamped_items: list[tuple[VisualIssue, list[int]]] = []
    for issue in ordered_issues:
        clamped = clamp_bbox(issue.bbox, img_w, img_h)
        if clamped is None:
            continue
        x, y, w, h = clamped
        x2 = min(img_w - 1, x + w)
        y2 = min(img_h - 1, y + h)
        if x2 <= x or y2 <= y:
            continue
        r, g, b = SEVERITY_COLORS_RGB[issue.severity]
        overlay_draw.rectangle([x, y, x2, y2], fill=(r, g, b, 36))
        clamped_items.append((issue, [x, y, x2 - x, y2 - y]))

    composited = Image.alpha_composite(base, overlay)
    draw = ImageDraw.Draw(composited)
    font = ImageFont.load_default()

    for issue, (x, y, w, h) in clamped_items:
        color = SEVERITY_COLORS_RGB[issue.severity]
        text_color = (15, 23, 42) if issue.severity == "P1" else (255, 255, 255)
        x2 = min(img_w - 1, x + w)
        y2 = min(img_h - 1, y + h)
        draw.rectangle([x, y, x2, y2], outline=color, width=2)

        label = f"{issue.severity} {issue.category}"
        try:
            left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
            tw, th = max(1, right - left), max(1, bottom - top)
        except Exception:
            tw, th = len(label) * 6, 11

        pill_w = tw + 10
        pill_h = th + 6
        px1 = max(0, min(img_w - pill_w, x))
        py1 = y - pill_h - 2 if y - pill_h - 2 >= 0 else min(max(0, y + 2), max(0, img_h - pill_h))
        px2 = min(img_w - 1, px1 + pill_w)
        py2 = min(img_h - 1, py1 + pill_h)
        if px2 > px1 and py2 > py1:
            draw.rectangle([px1, py1, px2, py2], fill=color)
            draw.text((px1 + 5, py1 + 3), label, fill=text_color, font=font)

    out = io.BytesIO()
    composited.convert("RGB").save(out, format="PNG")
    return out.getvalue()


def _count_issues(issues: Sequence[VisualIssue]) -> dict[str, int]:
    counts = {"P0": 0, "P1": 0, "P2": 0}
    for issue in issues:
        if issue.severity in counts:
            counts[issue.severity] += 1
    counts["total"] = len(issues)
    return counts


def _format_cls_summary(cls_value: Any, cls_rating: Any) -> str:
    """Format a compact single-line CLS summary string."""
    if isinstance(cls_value, (int, float)) and not isinstance(cls_value, bool):
        rating = (
            _sanitize_single_line(str(cls_rating))
            if cls_rating
            else (classify_cls(float(cls_value)) or "unknown")
        )
        return f"CLS: {float(cls_value):.3f} ({rating})"
    return "CLS: n/a"


def _format_a11y_summary(a11y_data: Any) -> str:
    """Format a compact single-line axe-core summary string."""
    if not isinstance(a11y_data, dict):
        return "axe-core: n/a"
    err = a11y_data.get("error")
    if err:
        safe_err = _truncate(_sanitize_single_line(str(err)), 80)
        return f"axe-core: error ({safe_err})"
    total = a11y_data.get("total_violations", 0)
    try:
        total_int = int(total)
    except (TypeError, ValueError):
        total_int = 0
    noun = "violation" if total_int == 1 else "violations"
    return f"axe-core: {total_int} {noun}"


async def run_headless_audit(
    url: str,
    viewport: ViewportName = "desktop",
    fast: bool = True,
    allow_localhost: bool = False,
    out_dir: str | Path | None = None,
    on_progress: ProgressCallback | None = None,
    include_a11y: bool = False,
) -> dict[str, Any]:
    """Run an end-to-end headless AgentView audit and optionally write all 6 output files."""
    if viewport not in ("desktop", "mobile"):
        raise ValueError(f"Unsupported viewport: {viewport!r}. Expected 'desktop' or 'mobile'.")

    effective_allow_localhost = bool(allow_localhost)
    validated_url = validate_target_url(url, allow_localhost=effective_allow_localhost)
    resolved_out_dir = validate_out_dir(out_dir) if out_dir is not None else None

    crawl_result = await crawl_page(
        url=validated_url,
        viewport=viewport,
        on_progress=on_progress,
        allow_localhost=effective_allow_localhost,
        include_a11y=bool(include_a11y),
    )

    if fast:
        ocr_fn: OCRCallable | None = _build_dom_text_ocr_fn(crawl_result.dom_elements)
        vision_result = await asyncio.to_thread(
            run_vision_audit,
            crawl_result.screenshot_bytes,
            crawl_result.dom_elements,
            "fast",
            ocr_fn=ocr_fn,
            status_code=crawl_result.status_code,
            html=crawl_result.raw_html,
            blocked_reason=crawl_result.blocked_reason,
        )
        annotated_png_bytes = await asyncio.to_thread(
            _annotate_screenshot_pillow,
            crawl_result.screenshot_bytes,
            vision_result.issues,
        )
    else:
        try:
            vision_result = await asyncio.to_thread(
                run_vision_audit,
                crawl_result.screenshot_bytes,
                crawl_result.dom_elements,
                "fast",
                ocr_fn=None,
                status_code=crawl_result.status_code,
                html=crawl_result.raw_html,
                blocked_reason=crawl_result.blocked_reason,
            )
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Vision OCR mode (--vision) requires optional OCR dependencies. "
                'Install them with: pip install -e ".[ocr]"'
            ) from exc
        annotated_png_bytes = base64.b64decode(vision_result.annotated_image_base64)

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
    blocked_reason = crawl_result.blocked_reason
    if is_blocked and not blocked_reason:
        blocked_reason = next(
            (issue.description for issue in vision_result.issues if issue.category == "agent_blocked"),
            "Automated access blocked by target site.",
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
        cls_issue = build_cls_issue(crawl_result.cls)
        if cls_issue is not None:
            combined_issues.append(cls_issue)
    severity_order = {"P0": 0, "P1": 1, "P2": 2}
    combined_issues.sort(key=lambda issue: (severity_order.get(issue.severity, 3), issue.category))

    serialized_issues = [
        {
            "severity": issue.severity,
            "category": issue.category,
            "description": sanitize_untrusted_text(issue.description),
            "bbox": list(issue.bbox),
        }
        for issue in combined_issues
    ]
    issue_counts = _count_issues(combined_issues)

    safe_final_url = _sanitize_single_line(crawl_result.final_url) or validated_url
    page_title = _sanitize_single_line(
        standards_result.open_graph.page_title
        or standards_result.facts.product_name
        or standards_result.facts.site_name
        or safe_final_url
    )

    written_files: dict[str, str] = {}
    if resolved_out_dir is not None:
        original_path = resolved_out_dir / "original.png"
        annotated_path = resolved_out_dir / "annotated.png"
        report_path = resolved_out_dir / "report.json"
        llms_path = resolved_out_dir / "llms.txt"
        mirror_path = resolved_out_dir / "page-mirror.md"
        schema_path = resolved_out_dir / "product-schema.json"

        written_files = {
            "original_png": str(original_path),
            "annotated_png": str(annotated_path),
            "report_json": str(report_path),
            "llms_txt": str(llms_path),
            "page_mirror_md": str(mirror_path),
            "product_schema_json": str(schema_path),
        }

    cls_rating = classify_cls(crawl_result.cls)
    report: dict[str, Any] = {
        "url": _sanitize_single_line(validated_url),
        "final_url": safe_final_url,
        "title": page_title,
        "viewport": viewport,
        "mode": "fast" if fast else "vision",
        "status_code": crawl_result.status_code,
        "blocked": is_blocked,
        "blocked_reason": sanitize_untrusted_text(blocked_reason) if blocked_reason else None,
        "crawl": {
            "cls": crawl_result.cls,
            "cls_rating": cls_rating,
        },
        "scores": {
            "overall": scores.overall_score,
            "visual": scores.visual_score,
            "comprehension": scores.comprehension_score,
            "comprehension_breakdown": {
                "llms_txt": scores.comprehension_breakdown.llms_txt_score,
                "json_ld": scores.comprehension_breakdown.json_ld_score,
                "semantic_headings": scores.comprehension_breakdown.semantic_headings_score,
                "product_facts": scores.comprehension_breakdown.product_facts_score,
                "total": scores.comprehension_breakdown.total,
            },
        },
        "issue_counts": issue_counts,
        "issues": serialized_issues,
        "standards": {
            "llms_txt_exists": standards_result.llms_txt.exists,
            "llms_txt_valid": standards_result.llms_txt.is_valid,
            "has_product_json_ld": standards_result.json_ld.has_product,
            "has_software_application_json_ld": standards_result.json_ld.has_software_application,
            "has_offer_json_ld": standards_result.json_ld.has_offer,
            "h1_count": standards_result.headings.h1_count,
            "h2_count": standards_result.headings.h2_count,
            "robots_txt_exists": standards_result.robots_ai.exists,
            "allowed_ai_agents": list(standards_result.robots_ai.allowed_agents),
        },
        "out_dir": str(resolved_out_dir) if resolved_out_dir is not None else None,
        "files": written_files,
    }
    if include_a11y:
        report["a11y"] = crawl_result.a11y_result

    if resolved_out_dir is not None:
        (resolved_out_dir / "original.png").write_bytes(crawl_result.screenshot_bytes)
        (resolved_out_dir / "annotated.png").write_bytes(annotated_png_bytes)
        (resolved_out_dir / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (resolved_out_dir / "llms.txt").write_text(
            artifacts.llms_txt,
            encoding="utf-8",
        )
        (resolved_out_dir / "page-mirror.md").write_text(
            frame_untrusted_content(artifacts.markdown_mirror) + "\n",
            encoding="utf-8",
        )
        schema_text = artifacts.json_ld_product
        if not schema_text.endswith("\n"):
            schema_text += "\n"
        (resolved_out_dir / "product-schema.json").write_text(
            schema_text,
            encoding="utf-8",
        )

    return report


def build_compact_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Build a compact (<600 tokens, zero base64) summary payload for stdout."""
    top_issues = [
        {
            "severity": item["severity"],
            "category": item["category"],
            "description": _truncate(item["description"], _SUMMARY_DESC_LIMIT),
        }
        for item in report.get("issues", [])[:_SUMMARY_MAX_ISSUES]
    ]
    file_names = [Path(p).name for p in report.get("files", {}).values()]
    crawl_meta = report.get("crawl") if isinstance(report.get("crawl"), dict) else {}
    cls_value = crawl_meta.get("cls")
    cls_rating = crawl_meta.get("cls_rating")

    summary: dict[str, Any] = {
        "url": _sanitize_single_line(report["url"]),
        "final_url": _sanitize_single_line(report["final_url"]),
        "title": _truncate(report.get("title", ""), _SUMMARY_TITLE_LIMIT),
        "viewport": report["viewport"],
        "mode": report["mode"],
        "blocked": report["blocked"],
        "blocked_reason": (
            _truncate(report["blocked_reason"], _SUMMARY_DESC_LIMIT)
            if report.get("blocked_reason")
            else None
        ),
        "scores": {
            "overall": report["scores"]["overall"],
            "visual": report["scores"]["visual"],
            "comprehension": report["scores"]["comprehension"],
        },
        "cls": cls_value,
        "cls_rating": cls_rating,
        "cls_summary": _format_cls_summary(cls_value, cls_rating),
        "issue_counts": report["issue_counts"],
        "top_issues": top_issues,
        "out_dir": report.get("out_dir"),
        "files": file_names,
    }
    if "a11y" in report:
        summary["a11y_summary"] = _format_a11y_summary(report.get("a11y"))
    return summary


def format_summary_json(report: dict[str, Any]) -> str:
    """Format the compact summary as UTF-8 JSON."""
    return json.dumps(build_compact_summary(report), indent=2, ensure_ascii=False)


def format_summary_markdown(report: dict[str, Any]) -> str:
    """Format the compact summary as concise Markdown."""
    summary = build_compact_summary(report)
    scores = summary["scores"]
    counts = summary["issue_counts"]
    safe_final_url = _sanitize_single_line(summary["final_url"])
    title = _sanitize_single_line(summary["title"]) or safe_final_url
    blocked_text = (
        f"yes ({_sanitize_single_line(summary['blocked_reason'])})" if summary["blocked"] else "no"
    )
    files_str = ", ".join(f"`{name}`" for name in summary["files"]) or "none"

    lines = [
        f"# AgentView Audit: {title}",
        "",
        f"- **URL**: {safe_final_url}",
        f"- **Viewport / Mode**: {summary['viewport']} / {summary['mode']}",
        f"- **Blocked**: {blocked_text}",
        (
            f"- **Scores**: Overall **{scores['overall']}**/100 "
            f"(Visual **{scores['visual']}**, Comprehension **{scores['comprehension']}**)"
        ),
        (
            f"- **Issues**: {counts['total']} total "
            f"(P0: {counts['P0']}, P1: {counts['P1']}, P2: {counts['P2']})"
        ),
        f"- **Layout Stability**: {summary['cls_summary']}",
    ]
    if "a11y_summary" in summary:
        lines.append(f"- **Accessibility**: {summary['a11y_summary']}")
    if summary.get("out_dir"):
        lines.append(f"- **Output Directory**: `{summary['out_dir']}`")
    lines.append(f"- **Files**: {files_str}")

    if summary["top_issues"]:
        lines.extend(["", "## Top Issues"])
        for item in summary["top_issues"]:
            safe_category = _sanitize_single_line(item["category"])
            safe_desc = _sanitize_single_line(item["description"])
            lines.append(f"- **[{item['severity']}] {safe_category}**: {safe_desc}")
    else:
        lines.extend(["", "## Top Issues", "- None detected."])

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the stdlib argparse CLI parser."""
    parser = argparse.ArgumentParser(
        prog="agentview",
        description="Headless AI agent legibility and LLM standards auditor.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit_parser = subparsers.add_parser(
        "audit",
        help="Audit a URL and write visual + structured artifacts to disk.",
    )
    audit_parser.add_argument("url", help="Target HTTP(S) URL to audit.")
    audit_parser.add_argument(
        "--viewport",
        choices=("desktop", "mobile"),
        default="desktop",
        help="Browser viewport preset (default: desktop).",
    )
    mode_group = audit_parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--fast",
        action="store_true",
        help="Fast DOM + WCAG + Pillow mode without EasyOCR (default).",
    )
    mode_group.add_argument(
        "--vision",
        action="store_true",
        help="Enable EasyOCR vision auditing (requires optional [ocr] dependencies).",
    )
    audit_parser.add_argument(
        "--a11y",
        action="store_true",
        default=False,
        help="Run optional offline axe-core accessibility audit (off by default).",
    )
    audit_parser.add_argument(
        "--allow-localhost",
        action="store_true",
        help="Allow auditing loopback/localhost URLs for local dev servers.",
    )
    audit_parser.add_argument(
        "--out-dir",
        default=DEFAULT_OUT_DIR,
        help=f"Output directory for the 6 audit artifacts (default: {DEFAULT_OUT_DIR}).",
    )
    audit_parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Compact stdout summary format (default: json).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning exit code 0, 2 (validation/usage), or 3 (crawl/blocked)."""
    _configure_windows_runtime()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_VALIDATION_ERROR

    if args.command != "audit":
        print(f"[agentview] Unsupported command: {args.command}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR

    fast_mode = not bool(args.vision)
    effective_allow_localhost = bool(args.allow_localhost)

    try:
        validate_target_url(args.url, allow_localhost=effective_allow_localhost)
        validate_out_dir(args.out_dir)
    except (SecurityError, ValueError) as exc:
        print(f"[agentview] Validation error: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR

    print(
        f"[agentview] Auditing {args.url} (viewport={args.viewport}, mode={'fast' if fast_mode else 'vision'})...",
        file=sys.stderr,
    )

    try:
        report = asyncio.run(
            run_headless_audit(
                url=args.url,
                viewport=args.viewport,
                fast=fast_mode,
                allow_localhost=effective_allow_localhost,
                out_dir=args.out_dir,
                include_a11y=bool(args.a11y),
            )
        )
    except (SecurityError, ValueError) as exc:
        print(f"[agentview] Validation error: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR
    except Exception as exc:
        print(f"[agentview] Audit failed: {exc}", file=sys.stderr)
        return EXIT_CRAWL_OR_BLOCKED_ERROR

    output_format: OutputFormat = args.format
    if output_format == "markdown":
        print(format_summary_markdown(report))
    else:
        print(format_summary_json(report))

    if report.get("blocked"):
        print(
            f"[agentview] Target blocked automated access: {report.get('blocked_reason')}",
            file=sys.stderr,
        )
        return EXIT_CRAWL_OR_BLOCKED_ERROR

    print(
        f"[agentview] Completed audit (overall={report['scores']['overall']}/100). "
        f"Artifacts written to {report['out_dir']}",
        file=sys.stderr,
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
