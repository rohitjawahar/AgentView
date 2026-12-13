"""Unit tests for the OpenCV + EasyOCR vision audit service and provider interface."""

from __future__ import annotations

import base64

import cv2
import numpy as np
import pytest

from app.services.crawler import DOMElementBox
from app.services.vision_audit import (
    FastVisionAuditProvider,
    OCRRegion,
    VlmVisionAuditProvider,
    compute_iou,
    compute_overlap_ratio,
    decode_screenshot,
    estimate_wcag_contrast_ratio,
    get_vision_provider,
    run_vision_audit,
)


def _encode_png(image_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image_bgr)
    assert ok
    return buf.tobytes()


def test_wcag_contrast_ratio_estimation() -> None:
    # Black text on pure white background -> high contrast (~21:1)
    high_contrast = np.full((60, 180, 3), 255, dtype=np.uint8)
    cv2.putText(high_contrast, "Buy Now", (15, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
    assert estimate_wcag_contrast_ratio(high_contrast) >= 15.0

    # Light gray (#B8B8B8) text on pure white background -> low contrast (< 4.5:1)
    low_contrast = np.full((60, 180, 3), 255, dtype=np.uint8)
    cv2.putText(
        low_contrast, "Buy Now", (15, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (184, 184, 184), 2
    )
    ratio = estimate_wcag_contrast_ratio(low_contrast)
    assert 1.2 < ratio < 4.5


def test_overlap_and_iou_math() -> None:
    cta = [100, 100, 100, 50]      # area = 5000
    overlay = [100, 125, 200, 100]  # intersects bottom half of CTA: 100x25 = 2500
    assert compute_overlap_ratio(cta, overlay) == pytest.approx(0.50)
    # union = 5000 + 20000 - 2500 = 22500
    assert compute_iou(cta, overlay) == pytest.approx(2500 / 22500)


def test_fast_provider_flags_all_four_issue_types_and_annotates() -> None:
    # Create a clean 800x600 white canvas
    img = np.full((600, 800, 3), 255, dtype=np.uint8)

    # 1. Clean high-contrast CTA button (should NOT be flagged)
    cv2.rectangle(img, (40, 40), (220, 90), (20, 40, 180), -1)
    cv2.putText(img, "Checkout", (60, 72), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

    # 2. Low-contrast button (light gray text on light background)
    cv2.rectangle(img, (40, 130), (220, 180), (240, 240, 240), -1)
    cv2.putText(img, "Details", (70, 162), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (185, 185, 185), 2)

    # 3. Tiny click target (20x20 px) with high-contrast text
    cv2.rectangle(img, (300, 40), (320, 60), (20, 20, 20), -1)

    # 4. Unlabeled icon-only button (44x44 px, crisp icon square inside, no OCR text)
    cv2.rectangle(img, (360, 40), (404, 84), (30, 30, 30), -1)
    cv2.circle(img, (382, 62), 10, (255, 255, 255), 2)

    # 5. Primary CTA occluded > 20% by sticky cookie banner
    cv2.rectangle(img, (40, 470), (220, 520), (15, 118, 110), -1)
    cv2.putText(img, "Add to Cart", (55, 502), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2)
    # Sticky cookie banner overlapping lower 60% of the Add to Cart button
    cv2.rectangle(img, (0, 490), (800, 600), (30, 41, 59), -1)
    # Accept button INSIDE the cookie banner (must NOT be flagged as occluded by its own banner)
    cv2.rectangle(img, (620, 520), (760, 565), (37, 99, 235), -1)
    cv2.putText(img, "Accept All", (635, 548), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

    dom_elements = [
        DOMElementBox(
            element_id="btn_clean",
            tag="button",
            element_type="button",
            text="Checkout",
            bbox=[40, 40, 180, 50],
            is_primary_cta=True,
        ),
        DOMElementBox(
            element_id="btn_low_contrast",
            tag="button",
            element_type="button",
            text="Details",
            bbox=[40, 130, 180, 50],
            is_primary_cta=True,
        ),
        DOMElementBox(
            element_id="link_tiny",
            tag="a",
            element_type="link",
            text="x",
            bbox=[300, 40, 20, 20],
            is_primary_cta=False,
        ),
        DOMElementBox(
            element_id="btn_icon_only",
            tag="button",
            element_type="button",
            text="",
            aria_label=None,
            bbox=[360, 40, 44, 44],
            is_primary_cta=True,
        ),
        DOMElementBox(
            element_id="btn_occluded",
            tag="button",
            element_type="button",
            text="Add to Cart",
            bbox=[40, 470, 180, 50],
            is_primary_cta=True,
            z_index=1,
        ),
        DOMElementBox(
            element_id="btn_inside_banner",
            tag="button",
            element_type="button",
            text="Accept All",
            bbox=[620, 520, 140, 45],
            is_primary_cta=True,
            z_index=100,
        ),
        DOMElementBox(
            element_id="ov_cookie",
            tag="div",
            role="dialog",
            element_type="overlay",
            text="Cookie Preferences",
            bbox=[0, 490, 800, 110],
            is_overlay=True,
            z_index=100,
            contained_element_ids=["btn_inside_banner"],
        ),
    ]

    # Deterministic OCR stub representing EasyOCR detections on the labeled buttons
    def fake_ocr(_image: np.ndarray) -> list[OCRRegion]:
        return [
            OCRRegion(text="Checkout", confidence=0.98, bbox=[58, 52, 120, 24]),
            OCRRegion(text="Details", confidence=0.85, bbox=[68, 142, 95, 24]),
            OCRRegion(text="Add to Cart", confidence=0.92, bbox=[54, 480, 130, 22]),
            OCRRegion(text="Accept All", confidence=0.95, bbox=[632, 530, 110, 24]),
        ]

    screenshot_bytes = _encode_png(img)
    result = run_vision_audit(screenshot_bytes, dom_elements, mode="fast", ocr_fn=fake_ocr)

    categories = {issue.category for issue in result.issues}
    assert "visual_occlusion" in categories
    assert "low_contrast" in categories
    assert "tiny_click_target" in categories
    assert "unlabeled_icon_button" in categories

    # Visual occlusion must be P0 and target only btn_occluded (not btn_inside_banner)
    occlusion_issues = [i for i in result.issues if i.category == "visual_occlusion"]
    assert len(occlusion_issues) == 1
    assert occlusion_issues[0].severity == "P0"
    assert occlusion_issues[0].bbox == [40, 470, 180, 50]

    # Visual score must reflect deductions and stay in 0-100
    assert 0 <= result.visual_score < 100
    assert result.provider == "fast"
    assert len(result.ui_contours) > 0

    # Annotated image decodes cleanly as a PNG matching original dimensions
    decoded_bytes = base64.b64decode(result.annotated_image_base64)
    annotated = decode_screenshot(decoded_bytes)
    assert annotated.shape == img.shape
    assert not np.array_equal(annotated, img)


def test_clean_page_scores_100() -> None:
    img = np.full((300, 500, 3), 255, dtype=np.uint8)
    cv2.rectangle(img, (50, 50), (230, 100), (15, 23, 42), -1)
    cv2.putText(img, "Get Started", (68, 82), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

    dom_elements = [
        DOMElementBox(
            element_id="btn_ok",
            tag="button",
            element_type="button",
            text="Get Started",
            bbox=[50, 50, 180, 50],
            is_primary_cta=True,
        )
    ]

    def fake_ocr(_image: np.ndarray) -> list[OCRRegion]:
        return [OCRRegion(text="Get Started", confidence=0.99, bbox=[65, 62, 130, 24])]

    result = run_vision_audit(_encode_png(img), dom_elements, mode="fast", ocr_fn=fake_ocr)
    assert result.issues == []
    assert result.visual_score == 100


def test_vlm_provider_stub_interface() -> None:
    provider = get_vision_provider("vlm")
    assert isinstance(provider, VlmVisionAuditProvider)
    assert provider.model_id == "nvidia/LocateAnything-3B"

    fast_provider = get_vision_provider("fast")
    assert isinstance(fast_provider, FastVisionAuditProvider)

    img = np.full((100, 100, 3), 255, dtype=np.uint8)
    with pytest.raises(NotImplementedError, match="nvidia/LocateAnything-3B"):
        provider.analyze(_encode_png(img), [])


def test_easyocr_cuda_auto_detect_falls_back_to_cpu(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import types
    from app.services import vision_audit

    calls: list[bool] = []

    class FakeReader:
        def __init__(self, langs, gpu=False, verbose=False):
            calls.append(gpu)
            if gpu:
                raise RuntimeError("CUDA OOM")

    monkeypatch.setattr(vision_audit, "_easyocr_reader", None)
    monkeypatch.setattr(vision_audit, "_easyocr_device", None)
    monkeypatch.setattr(vision_audit, "_detect_cuda_available", lambda: True)
    monkeypatch.setitem(
        __import__("sys").modules,
        "easyocr",
        types.SimpleNamespace(Reader=FakeReader),
    )

    with caplog.at_level("INFO", logger=vision_audit.__name__):
        reader = vision_audit._get_easyocr_reader()

    assert isinstance(reader, FakeReader)
    assert calls == [True, False]
    assert vision_audit._easyocr_device == "cpu"
    assert "device=cpu" in caplog.text
