"""FastAPI application entrypoint for AgentView."""

import asyncio
import base64
import os

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.schemas import AuditRequest, AuditResponse
from app.services.crawler import crawl_page
from app.services.generator import generate_agent_artifacts
from app.services.scorer import score_audit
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
        crawl_result = await crawl_page(url=target_url, viewport=request.viewport)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to crawl target URL '{target_url}': {exc}",
        ) from exc

    vision_result = await asyncio.to_thread(
        run_vision_audit,
        crawl_result.screenshot_bytes,
        crawl_result.dom_elements,
        "fast",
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

    artifacts = generate_agent_artifacts(standards_result)
    scores = score_audit(
        visual_score=vision_result.visual_score,
        standards=standards_result,
    )

    original_image_base64 = base64.b64encode(crawl_result.screenshot_bytes).decode("ascii")

    return AuditResponse(
        overall_score=scores.overall_score,
        visual_score=scores.visual_score,
        comprehension_score=scores.comprehension_score,
        original_image_base64=original_image_base64,
        annotated_image_base64=vision_result.annotated_image_base64,
        issues=vision_result.issues,
        artifacts=artifacts,
    )
