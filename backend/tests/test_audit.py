"""Offline fixture tests for AgentView vision auditing, artifact generation, scoring, and CORS."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.crawler import DOMElementBox
from app.services.generator import MISSING_FIELD_PLACEHOLDER, generate_agent_artifacts
from app.services.scorer import score_audit
from app.services.standards import analyze_standards, validate_llms_txt
from app.services.vision_audit import OCRRegion, run_vision_audit

FIXTURES_DIR = Path(__file__).parent / "fixtures"

GOOD_LLMS_TXT = """# Luma Studio

> Precision LED desk lighting engineered for eye comfort.

## Documentation

- [Technical Specifications](https://luma.example.com/docs/specs)
- [Bulk Studio Pricing](https://luma.example.com/pricing)
"""


def test_offline_good_fixture_passes_vision_and_generates_valid_artifacts() -> None:
    html = (FIXTURES_DIR / "good_page.html").read_text(encoding="utf-8")
    png_bytes = (FIXTURES_DIR / "good_page.png").read_bytes()

    dom_elements = [
        DOMElementBox(
            element_id="buy_cta",
            tag="button",
            element_type="button",
            text="Buy Now",
            bbox=[40, 110, 200, 50],
            is_primary_cta=True,
            z_index=1,
        )
    ]

    def fake_ocr(_img):
        return [
            OCRRegion(text="Aurora Desk Lamp", confidence=0.99, bbox=[40, 44, 280, 32]),
            OCRRegion(text="Buy Now", confidence=0.98, bbox=[80, 122, 110, 26]),
        ]

    vision = run_vision_audit(png_bytes, dom_elements, mode="fast", ocr_fn=fake_ocr)
    assert vision.issues == []
    assert vision.visual_score == 100

    standards = analyze_standards(
        html=html,
        url="https://luma.example.com/products/aurora-lamp",
        llms_txt_exists=True,
        llms_txt_content=GOOD_LLMS_TXT,
        robots_txt_exists=True,
        robots_txt_status=200,
        robots_txt_content="User-agent: *\nAllow: /\n",
    )
    artifacts = generate_agent_artifacts(standards)
    scores = score_audit(visual_score=vision.visual_score, standards=standards)

    assert validate_llms_txt(True, artifacts.llms_txt).is_valid is True
    assert "Aurora Desk Lamp" in artifacts.llms_txt
    assert "$79.00" in artifacts.markdown_mirror or "79.00" in artifacts.markdown_mirror

    parsed_ld = json.loads(artifacts.json_ld_product)
    assert parsed_ld["@context"] == "https://schema.org"
    assert parsed_ld["@type"] == "Product"
    assert parsed_ld["name"] == "Aurora Desk Lamp"
    assert parsed_ld["offers"]["price"] == "79.00"
    assert parsed_ld["offers"]["priceCurrency"] == "USD"

    assert scores.comprehension_score == 100
    assert scores.overall_score == 100


def test_offline_broken_fixture_flags_modal_and_low_contrast_and_generates_safe_artifacts() -> None:
    html = (FIXTURES_DIR / "broken_page.html").read_text(encoding="utf-8")
    png_bytes = (FIXTURES_DIR / "broken_page.png").read_bytes()

    dom_elements = [
        DOMElementBox(
            element_id="broken_cta",
            tag="button",
            element_type="button",
            text="Buy Now",
            bbox=[40, 260, 200, 50],
            is_primary_cta=True,
            z_index=1,
        ),
        DOMElementBox(
            element_id="accept_cookies",
            tag="button",
            element_type="button",
            text="Accept",
            bbox=[520, 355, 140, 50],
            is_primary_cta=True,
            z_index=100,
        ),
        DOMElementBox(
            element_id="cookie_modal",
            tag="div",
            role="dialog",
            element_type="overlay",
            text="We value your privacy. Accept cookies to continue.",
            bbox=[0, 285, 720, 195],
            is_overlay=True,
            z_index=100,
            contained_element_ids=["accept_cookies"],
        ),
    ]

    def fake_ocr(_img):
        return [
            OCRRegion(text="Buy Now", confidence=0.80, bbox=[80, 264, 110, 22]),
            OCRRegion(text="Accept", confidence=0.96, bbox=[550, 366, 84, 24]),
        ]

    vision = run_vision_audit(png_bytes, dom_elements, mode="fast", ocr_fn=fake_ocr)
    categories = {issue.category for issue in vision.issues}
    assert "visual_occlusion" in categories
    assert "low_contrast" in categories

    occlusion = [issue for issue in vision.issues if issue.category == "visual_occlusion"]
    assert len(occlusion) == 1
    assert occlusion[0].severity == "P0"
    assert occlusion[0].bbox == [40, 260, 200, 50]
    assert vision.visual_score < 75

    standards = analyze_standards(
        html=html,
        url="https://broken.example.com/",
        llms_txt_exists=False,
        llms_txt_content=None,
        robots_txt_exists=False,
    )
    artifacts = generate_agent_artifacts(standards)
    scores = score_audit(visual_score=vision.visual_score, standards=standards)

    # Generated /llms.txt is spec-compliant and never invents missing pricing
    assert validate_llms_txt(True, artifacts.llms_txt).is_valid is True
    assert MISSING_FIELD_PLACEHOLDER in artifacts.llms_txt

    # Generated JSON-LD is valid JSON and marks missing pricing/description clearly
    parsed_ld = json.loads(artifacts.json_ld_product)
    assert parsed_ld["@context"] == "https://schema.org"
    assert parsed_ld["@type"] in {"Product", "SoftwareApplication"}
    assert parsed_ld["offers"]["price"] == MISSING_FIELD_PLACEHOLDER
    assert parsed_ld["description"] == MISSING_FIELD_PLACEHOLDER

    assert scores.comprehension_score < 30
    assert scores.overall_score < 50


def test_cors_allows_localhost_3000() -> None:
    client = TestClient(app)
    response = client.options(
        "/api/audit",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_bot_block_detection_sets_p0_agent_blocked_and_zeroes_all_scores() -> None:
    png_bytes = (FIXTURES_DIR / "good_page.png").read_bytes()
    waf_html = (
        "<html><head><title>Access Denied</title></head>"
        "<body><h1>Access Denied</h1>"
        "<p>You don't have permission to access this resource on errors.edgesuite.net.</p>"
        "</body></html>"
    )

    # Trigger via HTTP 403
    vision_403 = run_vision_audit(png_bytes, [], mode="fast", status_code=403, html="<html></html>")
    assert vision_403.visual_score == 0
    assert len(vision_403.issues) == 1
    assert vision_403.issues[0].severity == "P0"
    assert vision_403.issues[0].category == "agent_blocked"

    # Trigger via block-page text signature even on HTTP 200
    vision_sig = run_vision_audit(png_bytes, [], mode="fast", status_code=200, html=waf_html)
    assert vision_sig.visual_score == 0
    assert vision_sig.issues[0].severity == "P0"
    assert vision_sig.issues[0].category == "agent_blocked"

    standards = analyze_standards(
        html=(FIXTURES_DIR / "good_page.html").read_text(encoding="utf-8"),
        url="https://blocked.example.com/",
        llms_txt_exists=True,
        llms_txt_content=GOOD_LLMS_TXT,
    )
    scores = score_audit(visual_score=vision_403.visual_score, standards=standards, is_blocked=True)
    assert scores.visual_score == 0
    assert scores.comprehension_score == 0
    assert scores.overall_score == 0
