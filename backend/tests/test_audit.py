"""Offline fixture tests for AgentView vision auditing, artifact generation, scoring, and CORS."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.crawler import _EXTRACT_DOM_SCRIPT, DOMElementBox
from app.services.generator import MISSING_FIELD_PLACEHOLDER, generate_agent_artifacts
from app.services.scorer import score_audit
from app.services.standards import analyze_standards, validate_llms_txt
from app.services.vision_audit import OCRRegion, run_vision_audit
from playwright.sync_api import sync_playwright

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


def test_json_ld_cross_validation_detects_price_currency_and_name_mismatches() -> None:
    # 1. Visible $49/mo vs. JSON-LD Offer.price: "29" -> P1 json_ld_mismatch with concrete fix
    html_price_mismatch = """<!DOCTYPE html>
    <html lang="en">
    <head>
      <title>Aurora Pro</title>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Aurora Pro",
        "offers": {"@type": "Offer", "price": "29", "priceCurrency": "USD"}
      }
      </script>
    </head>
    <body>
      <main>
        <h1>Aurora Pro</h1>
        <section><h2>Pricing</h2><p>Pro plan starts at $49/mo billed monthly.</p></section>
      </main>
    </body>
    </html>"""
    res_price = analyze_standards(html=html_price_mismatch, url="https://example.com/pro")
    price_issues = [i for i in res_price.consistency_issues if i.category == "json_ld_mismatch"]
    assert len(price_issues) == 1
    assert price_issues[0].severity == "P1"
    assert price_issues[0].bbox == [0, 0, 0, 0]
    assert "$49/mo" in price_issues[0].description
    assert "29" in price_issues[0].description
    assert "Update JSON-LD Offer.price" in price_issues[0].description

    # 2. Visible €49/mo vs. JSON-LD priceCurrency: "USD" -> P1 json_ld_mismatch
    html_currency_mismatch = """<!DOCTYPE html>
    <html lang="en">
    <head>
      <title>Aurora EU</title>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Aurora EU",
        "offers": {"@type": "Offer", "price": "49.00", "priceCurrency": "USD"}
      }
      </script>
    </head>
    <body>
      <main>
        <h1>Aurora EU</h1>
        <section><h2>Pricing</h2><p>Starter plan is €49/mo.</p></section>
      </main>
    </body>
    </html>"""
    res_curr = analyze_standards(html=html_currency_mismatch, url="https://example.com/eu")
    curr_issues = [i for i in res_curr.consistency_issues if i.category == "json_ld_mismatch"]
    assert len(curr_issues) == 1
    assert curr_issues[0].severity == "P1"
    assert curr_issues[0].bbox == [0, 0, 0, 0]
    assert "EUR" in curr_issues[0].description
    assert "USD" in curr_issues[0].description
    assert "Update JSON-LD Offer.priceCurrency" in curr_issues[0].description

    # 3. Visible <h1>Aurora Lamp</h1> vs. JSON-LD name: "Totally Different Widget" -> P1 json_ld_mismatch
    html_name_mismatch = """<!DOCTYPE html>
    <html lang="en">
    <head>
      <title>Aurora Lamp</title>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Totally Different Widget",
        "offers": {"@type": "Offer", "price": "49", "priceCurrency": "USD"}
      }
      </script>
    </head>
    <body>
      <main>
        <h1>Aurora Lamp</h1>
        <section><h2>Pricing</h2><p>Pro plan is $49/mo.</p></section>
      </main>
    </body>
    </html>"""
    res_name = analyze_standards(html=html_name_mismatch, url="https://example.com/lamp")
    name_issues = [i for i in res_name.consistency_issues if i.category == "json_ld_mismatch"]
    assert len(name_issues) == 1
    assert name_issues[0].severity == "P1"
    assert name_issues[0].bbox == [0, 0, 0, 0]
    assert "Totally Different Widget" in name_issues[0].description
    assert "Aurora Lamp" in name_issues[0].description
    assert "Align JSON-LD name" in name_issues[0].description

    # 4. Matching price (49 == 49.00), currency, and name -> zero json_ld_mismatch issues & scoring parity
    html_matching = """<!DOCTYPE html>
    <html lang="en">
    <head>
      <title>Aurora Lamp</title>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Aurora Lamp",
        "description": "Precision desk lamp for focused work.",
        "offers": {"@type": "Offer", "price": "49.00", "priceCurrency": "USD"}
      }
      </script>
    </head>
    <body>
      <main>
        <h1>Aurora Lamp</h1>
        <section><h2>Pricing</h2><p>Standard plan is $49/mo.</p></section>
      </main>
    </body>
    </html>"""
    res_match = analyze_standards(
        html=html_matching,
        url="https://example.com/lamp",
        llms_txt_exists=True,
        llms_txt_content=GOOD_LLMS_TXT,
        robots_txt_exists=True,
        robots_txt_status=200,
        robots_txt_content="User-agent: *\nAllow: /\n",
    )
    assert res_match.consistency_issues == []

    # Scoring parity: existing good_page.html fixture yields zero mismatches and preserves 100/100 scores
    good_html = (FIXTURES_DIR / "good_page.html").read_text(encoding="utf-8")
    good_standards = analyze_standards(
        html=good_html,
        url="https://luma.example.com/products/aurora-lamp",
        llms_txt_exists=True,
        llms_txt_content=GOOD_LLMS_TXT,
        robots_txt_exists=True,
        robots_txt_status=200,
        robots_txt_content="User-agent: *\nAllow: /\n",
    )
    assert good_standards.consistency_issues == []
    scores = score_audit(visual_score=100, standards=good_standards)
    assert scores.comprehension_score == 100
    assert scores.overall_score == 100


def test_extended_interactive_labeling_inputs_and_non_semantic_controls() -> None:
    png_bytes = (FIXTURES_DIR / "good_page.png").read_bytes()

    dom_elements = [
        # Unlabeled <input>, <select>, <textarea> -> P1 each
        DOMElementBox(
            element_id="unlabeled_input",
            tag="input",
            element_type="input",
            text="",
            aria_label=None,
            has_accessible_label=False,
            bbox=[40, 40, 180, 40],
        ),
        DOMElementBox(
            element_id="unlabeled_select",
            tag="select",
            element_type="input",
            text="",
            aria_label=None,
            has_accessible_label=False,
            bbox=[40, 90, 180, 40],
        ),
        DOMElementBox(
            element_id="unlabeled_textarea",
            tag="textarea",
            element_type="input",
            text="",
            aria_label=None,
            has_accessible_label=False,
            bbox=[40, 140, 180, 50],
        ),
        # Labeled <input> -> NOT flagged
        DOMElementBox(
            element_id="labeled_input",
            tag="input",
            element_type="input",
            text="",
            aria_label="Email address",
            has_accessible_label=True,
            bbox=[40, 200, 180, 40],
        ),
        # Clickable non-semantic <div role="button"> lacking accessible name -> P1
        DOMElementBox(
            element_id="div_unlabeled",
            tag="div",
            role="button",
            element_type="button",
            text="",
            aria_label=None,
            has_accessible_label=False,
            bbox=[260, 40, 44, 44],
        ),
        # Clickable non-semantic <span onclick> with aria-label only -> P2
        DOMElementBox(
            element_id="span_aria_only",
            tag="span",
            element_type="button",
            text="",
            aria_label="Open menu",
            has_accessible_label=True,
            bbox=[260, 95, 44, 44],
        ),
        # Clickable non-semantic <div role="button"> with visible text -> NOT flagged
        DOMElementBox(
            element_id="div_visible_text",
            tag="div",
            role="button",
            element_type="button",
            text="Add to Bag",
            aria_label=None,
            has_accessible_label=False,
            bbox=[260, 150, 120, 44],
        ),
        # Clickable non-semantic <span onclick> with visible text AND aria-label -> NOT flagged
        DOMElementBox(
            element_id="span_visible_and_aria",
            tag="span",
            element_type="button",
            text="Continue",
            aria_label="Continue checkout",
            has_accessible_label=True,
            bbox=[260, 205, 120, 44],
        ),
    ]

    vision = run_vision_audit(png_bytes, dom_elements, mode="fast", ocr_fn=lambda _img: [])
    unlabeled = [i for i in vision.issues if i.category == "unlabeled_icon_button"]
    by_bbox = {tuple(i.bbox): i for i in unlabeled}

    # Unlabeled input/select/textarea flagged P1
    assert by_bbox[(40, 40, 180, 40)].severity == "P1"
    assert "<input>" in by_bbox[(40, 40, 180, 40)].description
    assert by_bbox[(40, 90, 180, 40)].severity == "P1"
    assert "<select>" in by_bbox[(40, 90, 180, 40)].description
    assert by_bbox[(40, 140, 180, 50)].severity == "P1"
    assert "<textarea>" in by_bbox[(40, 140, 180, 50)].description

    # Labeled input NOT flagged
    assert (40, 200, 180, 40) not in by_bbox

    # Non-semantic clickable controls: unlabeled -> P1, aria-only -> P2, visible text -> NOT flagged
    assert by_bbox[(260, 40, 44, 44)].severity == "P1"
    assert "<div>" in by_bbox[(260, 40, 44, 44)].description
    assert by_bbox[(260, 95, 44, 44)].severity == "P2"
    assert "<span>" in by_bbox[(260, 95, 44, 44)].description
    assert (260, 150, 120, 44) not in by_bbox
    assert (260, 205, 120, 44) not in by_bbox


def test_extract_dom_script_resolves_form_labels_and_aria_labelledby() -> None:
    html = """<!DOCTYPE html>
    <html lang="en">
    <body style="margin:0;padding:24px;background:#ffffff;color:#111111;font-family:sans-serif;">
      <label for="email-input">Work Email</label>
      <input id="email-input" type="email" style="width:180px;height:36px;display:block;margin-bottom:8px;" />

      <label style="display:block;margin-bottom:8px;">
        Company Name
        <input id="wrapping-input" type="text" style="width:180px;height:36px;display:block;" />
      </label>

      <input id="aria-input" type="text" aria-label="Search docs" style="width:180px;height:36px;display:block;margin-bottom:8px;" />

      <span id="notes-lbl" style="display:block;">Additional Notes</span>
      <input id="labelledby-input" type="text" aria-labelledby="notes-lbl" style="width:180px;height:36px;display:block;margin-bottom:8px;" />

      <input id="bare-input" type="text" placeholder="Unlabeled" style="width:180px;height:36px;display:block;margin-bottom:8px;" />

      <div id="div-unlabeled" role="button" style="width:40px;height:40px;background:#111;display:inline-block;"></div>
      <span id="span-labelled" onclick="void(0)" aria-labelledby="notes-lbl" style="width:40px;height:40px;background:#111;display:inline-block;"></span>
      <div id="div-text" role="button" style="width:120px;height:40px;background:#111;color:#fff;display:inline-block;">Save Draft</div>
    </body>
    </html>"""

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1000, "height": 800})
            page.set_content(html)
            screenshot_bytes = page.screenshot(type="png", full_page=True)
            raw_elements = page.evaluate(_EXTRACT_DOM_SCRIPT, 3600)
        finally:
            browser.close()

    boxes = [DOMElementBox(**item) for item in raw_elements]
    vision = run_vision_audit(screenshot_bytes, boxes, mode="fast", ocr_fn=lambda _img: [])

    labeled_inputs = [b for b in boxes if b.element_type == "input" and b.has_accessible_label]
    unlabeled_inputs = [b for b in boxes if b.element_type == "input" and not b.has_accessible_label]
    assert len(labeled_inputs) == 4
    assert {b.aria_label for b in labeled_inputs} == {
        "Work Email",
        "Company Name",
        "Search docs",
        "Additional Notes",
    }
    assert len(unlabeled_inputs) == 1

    unlabeled_issues = [i for i in vision.issues if i.category == "unlabeled_icon_button"]
    # Expect exactly 3 issues: bare-input (P1), div-unlabeled (P1), span-labelled (P2)
    assert len(unlabeled_issues) == 3
    severities = sorted(i.severity for i in unlabeled_issues)
    assert severities == ["P1", "P1", "P2"]
    assert any("<input>" in i.description and i.severity == "P1" for i in unlabeled_issues)
    assert any("<div>" in i.description and i.severity == "P1" for i in unlabeled_issues)
    assert any("<span>" in i.description and i.severity == "P2" for i in unlabeled_issues)

