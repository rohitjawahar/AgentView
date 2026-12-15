"""FastAPI application entrypoint for AgentView."""

import asyncio
import base64
import json
import os
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import HttpUrl

from app.schemas import AuditRequest, AuditResponse
from app.services.crawler import ProgressCallback, crawl_page
from app.services.generator import generate_agent_artifacts
from app.services.scorer import score_audit
from app.services.security import (
    SecurityError,
    allow_localhost_from_env,
    sanitize_untrusted_text,
    validate_target_url,
)
from app.services.standards import analyze_standards
from app.services.vision_audit import run_vision_audit

APP_VERSION = "0.1.0"

app = FastAPI(
    title="AgentView API",
    description=(
        "Audits web pages for vision-based AI agent legibility and structured "
        "LLM product fact extraction."
    ),
    version=APP_VERSION,
)

cors_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000",
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in cors_origins if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    safe_event = event.replace("\r", "").replace("\n", "").strip() or "message"
    safe_data = json.dumps(payload, ensure_ascii=False).replace("\r", " ").replace("\n", " ")
    return f"event: {safe_event}\ndata: {safe_data}\n\n"


async def _run_audit_pipeline(
    target_url: str,
    viewport: Literal["desktop", "mobile"],
    on_progress: ProgressCallback | None = None,
) -> AuditResponse:
    crawl_result = await crawl_page(
        url=target_url,
        viewport=viewport,
        on_progress=on_progress,
    )

    if on_progress is not None:
        on_progress(
            {
                "stage": "analyzing",
                "percent": 75,
                "message": "Running computer vision contrast, occlusion, and OCR checks...",
            }
        )

    vision_result = await asyncio.to_thread(
        run_vision_audit,
        crawl_result.screenshot_bytes,
        crawl_result.dom_elements,
        "fast",
        status_code=crawl_result.status_code,
        html=crawl_result.raw_html,
        blocked_reason=crawl_result.blocked_reason,
    )

    if on_progress is not None:
        on_progress(
            {
                "stage": "generating",
                "percent": 90,
                "message": "Parsing structured standards and generating /llms.txt + JSON-LD...",
            }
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

    original_image_base64 = base64.b64encode(crawl_result.screenshot_bytes).decode("ascii")
    sanitized_issues = [
        issue.model_copy(
            update={
                "description": sanitize_untrusted_text(issue.description)
                or "Visual legibility issue detected."
            }
        )
        for issue in combined_issues
    ]

    return AuditResponse(
        overall_score=scores.overall_score,
        visual_score=scores.visual_score,
        comprehension_score=scores.comprehension_score,
        original_image_base64=original_image_base64,
        annotated_image_base64=vision_result.annotated_image_base64,
        issues=sanitized_issues,
        artifacts=artifacts,
    )


@app.get("/api/health", tags=["Health"])
async def health_check() -> dict[str, str]:
    """Return service health status."""
    return {
        "status": "ok",
        "service": "agentview-api",
        "version": APP_VERSION,
    }


@app.post("/api/audit", response_model=AuditResponse, tags=["Audit"])
async def audit_url(request: AuditRequest) -> AuditResponse:
    """Run a full visual legibility and LLM comprehension audit on a public URL."""
    target_url = str(request.url)
    try:
        validate_target_url(target_url, allow_localhost=allow_localhost_from_env())
    except SecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        return await _run_audit_pipeline(target_url, request.viewport)
    except SecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to crawl target URL '{target_url}': {exc}",
        ) from exc


@app.get("/api/audit/stream", tags=["Audit"])
async def audit_url_stream(
    url: HttpUrl = Query(..., description="Public HTTP(S) URL of the page to audit."),
    viewport: Literal["desktop", "mobile"] = Query(default="desktop"),
) -> StreamingResponse:
    """Stream live audit progress frames and final AuditResponse via Server-Sent Events."""
    target_url = str(url)
    try:
        validate_target_url(target_url, allow_localhost=allow_localhost_from_env())
    except SecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def event_generator():
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        def emit(payload: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, ("progress", payload))

        async def runner() -> None:
            try:
                result = await _run_audit_pipeline(target_url, viewport, on_progress=emit)
                await queue.put(("complete", result.model_dump()))
            except Exception as exc:
                await queue.put(
                    ("error", {"detail": f"Failed to audit target URL '{target_url}': {exc}"})
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_name, data = item
                yield _format_sse(event_name, data)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
