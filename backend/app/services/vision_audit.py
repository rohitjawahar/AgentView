"""Vision auditing service for detecting AI agent navigation blockers on screenshots."""

from __future__ import annotations

import base64
import threading
from abc import ABC, abstractmethod
from typing import Callable, Literal, Sequence

import cv2
import numpy as np
from pydantic import BaseModel, Field

from app.schemas import VisualIssue
from app.services.crawler import DOMElementBox

VisionMode = Literal["fast", "vlm"]

# Thresholds for the 4 core vision-agent navigation checks
WCAG_MIN_CONTRAST_RATIO = 4.5
MIN_CLICK_TARGET_PX = 32
OCCLUSION_OVERLAP_THRESHOLD = 0.20

# BGR color palette for annotated screenshot rendering
SEVERITY_COLORS_BGR: dict[Literal["P0", "P1", "P2"], tuple[int, int, int]] = {
    "P0": (48, 48, 239),   # Red (#EF3030)
    "P1": (11, 158, 245),  # Amber (#F59E0B)
    "P2": (246, 130, 59),  # Blue (#3B82F6)
}

SEVERITY_TEXT_COLORS_BGR: dict[Literal["P0", "P1", "P2"], tuple[int, int, int]] = {
    "P0": (255, 255, 255),
    "P1": (15, 23, 42),
    "P2": (255, 255, 255),
}

SEVERITY_PENALTIES: dict[Literal["P0", "P1", "P2"], int] = {
    "P0": 22,
    "P1": 9,
    "P2": 4,
}


class OCRRegion(BaseModel):
    """Text region detected by OCR on a page screenshot."""

    text: str
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: list[int] = Field(min_length=4, max_length=4)


class VisionAuditResult(BaseModel):
    """Structured output returned by a vision audit provider."""

    visual_score: int = Field(ge=0, le=100)
    annotated_image_base64: str
    issues: list[VisualIssue] = Field(default_factory=list)
    ocr_regions: list[OCRRegion] = Field(default_factory=list)
    ui_contours: list[list[int]] = Field(default_factory=list)
    provider: VisionMode = "fast"


OCRCallable = Callable[[np.ndarray], list[OCRRegion]]

_easyocr_reader = None
_easyocr_lock = threading.Lock()


def _get_easyocr_reader():
    """Lazily initialize a CPU-friendly EasyOCR reader singleton."""
    global _easyocr_reader
    if _easyocr_reader is None:
        with _easyocr_lock:
            if _easyocr_reader is None:
                import easyocr

                _easyocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _easyocr_reader


def decode_screenshot(screenshot_bytes: bytes) -> np.ndarray:
    """Decode PNG/JPEG screenshot bytes into an OpenCV BGR image."""
    buffer = np.frombuffer(screenshot_bytes, dtype=np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Unable to decode screenshot bytes into an image.")
    return image


def clamp_bbox(bbox: Sequence[int], img_w: int, img_h: int) -> list[int] | None:
    """Clamp [x, y, w, h] to image bounds; return None if area is empty."""
    x, y, w, h = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])
    x1 = max(0, min(img_w, x))
    y1 = max(0, min(img_h, y))
    x2 = max(0, min(img_w, x + w))
    y2 = max(0, min(img_h, y + h))
    cw = x2 - x1
    ch = y2 - y1
    if cw <= 0 or ch <= 0:
        return None
    return [x1, y1, cw, ch]


def compute_box_intersection(box_a: Sequence[int], box_b: Sequence[int]) -> int:
    """Return intersection area in pixels between two [x, y, w, h] boxes."""
    ax1, ay1, aw, ah = box_a
    bx1, by1, bw, bh = box_b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0
    return int((ix2 - ix1) * (iy2 - iy1))


def compute_iou(box_a: Sequence[int], box_b: Sequence[int]) -> float:
    """Return Intersection-over-Union (IoU) for two [x, y, w, h] boxes."""
    inter = compute_box_intersection(box_a, box_b)
    if inter <= 0:
        return 0.0
    area_a = max(0, box_a[2]) * max(0, box_a[3])
    area_b = max(0, box_b[2]) * max(0, box_b[3])
    union = area_a + area_b - inter
    if union <= 0:
        return 0.0
    return float(inter / union)


def compute_overlap_ratio(target_box: Sequence[int], overlay_box: Sequence[int]) -> float:
    """Return fraction of target_box area covered by overlay_box (0.0 to 1.0)."""
    target_area = max(0, target_box[2]) * max(0, target_box[3])
    if target_area <= 0:
        return 0.0
    inter = compute_box_intersection(target_box, overlay_box)
    return float(inter / target_area)


def _relative_luminance_map(crop_bgr: np.ndarray) -> np.ndarray:
    """Compute WCAG 2.1 relative luminance for every pixel in a BGR crop."""
    rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB).astype(np.float64) / 255.0
    linear = np.where(rgb <= 0.03928, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * linear[:, :, 0] + 0.7152 * linear[:, :, 1] + 0.0722 * linear[:, :, 2]


def estimate_wcag_contrast_ratio(crop_bgr: np.ndarray) -> float:
    """Estimate foreground/background WCAG contrast ratio for a cropped UI/text region.

    Uses Otsu thresholding on per-pixel WCAG relative luminance to separate
    foreground ink from background fill, then samples robust percentiles from each
    cluster to minimize anti-aliasing bias.
    """
    if crop_bgr.size == 0:
        return 1.0

    h, w = crop_bgr.shape[:2]
    # Slightly inset larger button/container crops to avoid outer 1px focus rings/borders.
    if w >= 12 and h >= 12:
        inset_x = min(2, w // 10)
        inset_y = min(2, h // 10)
        if inset_x > 0 and inset_y > 0:
            crop_bgr = crop_bgr[inset_y : h - inset_y, inset_x : w - inset_x]

    lum = _relative_luminance_map(crop_bgr)
    lum_u8 = np.clip(np.round(lum * 255.0), 0, 255).astype(np.uint8)

    if int(lum_u8.max()) - int(lum_u8.min()) <= 1:
        return 1.0

    thresh, _ = cv2.threshold(lum_u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    dark_pixels = lum[lum_u8 <= thresh]
    light_pixels = lum[lum_u8 > thresh]

    if dark_pixels.size == 0 or light_pixels.size == 0:
        return 1.0

    l_dark = float(np.percentile(dark_pixels, 20))
    l_light = float(np.percentile(light_pixels, 80))
    return float((l_light + 0.05) / (l_dark + 0.05))


def detect_ui_contours(image_bgr: np.ndarray) -> list[list[int]]:
    """Detect high-salience rectangular UI contours using OpenCV edge detection."""
    img_h, img_w = image_bgr.shape[:2]
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(blurred, 50, 150)

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    ui_boxes: list[list[int]] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w < 16 or h < 16:
            continue
        if w > int(img_w * 0.95) and h > int(img_h * 0.95):
            continue
        if w * h < 256:
            continue
        ui_boxes.append([int(x), int(y), int(w), int(h)])

    return ui_boxes


def detect_ocr_regions(
    image_bgr: np.ndarray,
    min_confidence: float = 0.25,
) -> list[OCRRegion]:
    """Run CPU EasyOCR on a BGR screenshot and return axis-aligned OCRRegion items."""
    img_h, img_w = image_bgr.shape[:2]
    reader = _get_easyocr_reader()
    image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    raw_results = reader.readtext(image_rgb)

    regions: list[OCRRegion] = []
    for quad, text, conf in raw_results:
        cleaned = str(text).strip()
        confidence = float(conf)
        if not cleaned or confidence < min_confidence:
            continue

        xs = [int(round(pt[0])) for pt in quad]
        ys = [int(round(pt[1])) for pt in quad]
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
        clamped = clamp_bbox([x1, y1, x2 - x1, y2 - y1], img_w, img_h)
        if clamped is None:
            continue

        regions.append(
            OCRRegion(
                text=cleaned,
                confidence=min(1.0, max(0.0, confidence)),
                bbox=clamped,
            )
        )

    return regions


def _ocr_overlaps_box(ocr_box: Sequence[int], target_box: Sequence[int]) -> bool:
    """Return True when an OCR text box belongs visually inside target_box."""
    ox, oy, ow, oh = ocr_box
    tx, ty, tw, th = target_box
    cx = ox + ow / 2.0
    cy = oy + oh / 2.0

    # Center inside target (with 2px tolerance for tight buttons)
    if (tx - 2) <= cx <= (tx + tw + 2) and (ty - 2) <= cy <= (ty + th + 2):
        return True

    inter = compute_box_intersection(ocr_box, target_box)
    ocr_area = max(1, ow * oh)
    target_area = max(1, tw * th)
    return (inter / ocr_area) >= 0.30 or (inter / target_area) >= 0.15


def calculate_visual_score(issues: Sequence[VisualIssue]) -> int:
    """Compute a 0-100 Agent Visual Legibility Score from detected issues."""
    score = 100
    for issue in issues:
        score -= SEVERITY_PENALTIES[issue.severity]
    return max(0, min(100, score))


def annotate_screenshot(
    image_bgr: np.ndarray,
    issues: Sequence[VisualIssue],
) -> str:
    """Draw color-coded bounding boxes and severity labels, returning base64 PNG."""
    canvas = image_bgr.copy()
    img_h, img_w = canvas.shape[:2]

    # Draw P2 first, then P1, then P0 so critical P0 blockers remain clearly visible on top.
    draw_order = {"P2": 0, "P1": 1, "P0": 2}
    sorted_issues = sorted(issues, key=lambda item: draw_order[item.severity])

    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.45
    font_thickness = 1

    for issue in sorted_issues:
        clamped = clamp_bbox(issue.bbox, img_w, img_h)
        if clamped is None:
            continue
        x, y, w, h = clamped
        x2, y2 = x + w, y + h

        color = SEVERITY_COLORS_BGR[issue.severity]
        text_color = SEVERITY_TEXT_COLORS_BGR[issue.severity]

        # Subtle semi-transparent highlight inside the bounding box
        overlay = canvas.copy()
        cv2.rectangle(overlay, (x, y), (x2, y2), color, thickness=-1)
        cv2.addWeighted(overlay, 0.14, canvas, 0.86, 0, canvas)

        # Crisp solid border
        cv2.rectangle(canvas, (x, y), (x2, y2), color, thickness=2)

        # Compact pill label above (or inside top of) the box
        label = f"{issue.severity} {issue.category}"
        (text_w, text_h), baseline = cv2.getTextSize(
            label, font, font_scale, font_thickness
        )
        pad_x = 5
        pad_y = 4
        pill_w = text_w + pad_x * 2
        pill_h = text_h + baseline + pad_y * 2

        pill_x1 = max(0, min(img_w - pill_w, x))
        pill_y1 = y - pill_h - 2
        if pill_y1 < 0:
            pill_y1 = min(max(0, y + 2), max(0, img_h - pill_h))
        pill_x2 = min(img_w, pill_x1 + pill_w)
        pill_y2 = min(img_h, pill_y1 + pill_h)

        cv2.rectangle(canvas, (pill_x1, pill_y1), (pill_x2, pill_y2), color, thickness=-1)
        cv2.putText(
            canvas,
            label,
            (pill_x1 + pad_x, pill_y2 - baseline - pad_y + 1),
            font,
            font_scale,
            text_color,
            font_thickness,
            cv2.LINE_AA,
        )

    ok, encoded = cv2.imencode(".png", canvas)
    if not ok:
        raise RuntimeError("Failed to encode annotated screenshot to PNG.")
    return base64.b64encode(encoded.tobytes()).decode("ascii")


class VisionAuditProvider(ABC):
    """Abstract provider interface for vision-based agent legibility auditing."""

    mode: VisionMode

    @abstractmethod
    def analyze(
        self,
        screenshot_bytes: bytes,
        dom_elements: Sequence[DOMElementBox],
    ) -> VisionAuditResult:
        """Audit a page screenshot + DOM bounding boxes and return annotated results."""


class FastVisionAuditProvider(VisionAuditProvider):
    """CPU-friendly vision auditor backed by OpenCV contours and EasyOCR."""

    mode: VisionMode = "fast"

    def __init__(self, ocr_fn: OCRCallable | None = None) -> None:
        self._ocr_fn = ocr_fn or detect_ocr_regions

    def analyze(
        self,
        screenshot_bytes: bytes,
        dom_elements: Sequence[DOMElementBox],
    ) -> VisionAuditResult:
        image_bgr = decode_screenshot(screenshot_bytes)
        img_h, img_w = image_bgr.shape[:2]

        ui_contours = detect_ui_contours(image_bgr)
        ocr_regions = self._ocr_fn(image_bgr)

        issues: list[VisualIssue] = []

        interactive_elements = [
            el for el in dom_elements if el.element_type in {"button", "link", "input"}
        ]
        overlay_elements = [
            el for el in dom_elements if el.is_overlay or el.element_type == "overlay"
        ]

        issues.extend(self._check_visual_occlusion(interactive_elements, overlay_elements))
        issues.extend(self._check_tiny_click_targets(interactive_elements))
        issues.extend(self._check_low_contrast(image_bgr, interactive_elements, ocr_regions, img_w, img_h))
        issues.extend(self._check_unlabeled_icon_buttons(interactive_elements, ocr_regions, ui_contours))

        # Order issues P0 -> P1 -> P2 for clean reporting
        priority_rank = {"P0": 0, "P1": 1, "P2": 2}
        issues.sort(key=lambda item: (priority_rank[item.severity], item.category))

        visual_score = calculate_visual_score(issues)
        annotated_b64 = annotate_screenshot(image_bgr, issues)

        return VisionAuditResult(
            visual_score=visual_score,
            annotated_image_base64=annotated_b64,
            issues=issues,
            ocr_regions=ocr_regions,
            ui_contours=ui_contours,
            provider=self.mode,
        )

    def _check_visual_occlusion(
        self,
        interactive_elements: Sequence[DOMElementBox],
        overlay_elements: Sequence[DOMElementBox],
    ) -> list[VisualIssue]:
        """Flag overlays/modals overlapping > 20% of primary buttons or CTAs."""
        issues: list[VisualIssue] = []
        primary_targets = [
            el for el in interactive_elements if el.is_primary_cta or el.element_type == "button"
        ]

        for target in primary_targets:
            best_overlap = 0.0
            best_iou = 0.0
            blocking_overlay: DOMElementBox | None = None

            for overlay in overlay_elements:
                if target.element_id in overlay.contained_element_ids:
                    continue
                if target.z_index > overlay.z_index:
                    continue

                overlap = compute_overlap_ratio(target.bbox, overlay.bbox)
                if overlap > OCCLUSION_OVERLAP_THRESHOLD and overlap > best_overlap:
                    best_overlap = overlap
                    best_iou = compute_iou(target.bbox, overlay.bbox)
                    blocking_overlay = overlay

            if blocking_overlay is not None:
                target_label = target.text or target.aria_label or f"<{target.tag}>"
                issues.append(
                    VisualIssue(
                        severity="P0",
                        category="visual_occlusion",
                        description=(
                            f"Sticky/modal overlay blocks {best_overlap * 100:.0f}% of primary "
                            f"CTA '{target_label}' (IoU={best_iou:.2f}), preventing reliable clicks."
                        ),
                        bbox=list(target.bbox),
                    )
                )

        return issues

    def _check_tiny_click_targets(
        self,
        interactive_elements: Sequence[DOMElementBox],
    ) -> list[VisualIssue]:
        """Flag interactive click targets smaller than 32x32 px."""
        issues: list[VisualIssue] = []
        for el in interactive_elements:
            _, _, w, h = el.bbox
            if w < MIN_CLICK_TARGET_PX or h < MIN_CLICK_TARGET_PX:
                severity: Literal["P1", "P2"] = (
                    "P1"
                    if (w < 24 or h < 24 or el.element_type in {"button", "input"})
                    else "P2"
                )
                label = el.text or el.aria_label or f"<{el.tag}>"
                issues.append(
                    VisualIssue(
                        severity=severity,
                        category="tiny_click_target",
                        description=(
                            f"Interactive {el.element_type} '{label}' is {w}x{h}px "
                            f"(minimum {MIN_CLICK_TARGET_PX}x{MIN_CLICK_TARGET_PX}px recommended "
                            "to avoid vision-agent misclicks)."
                        ),
                        bbox=list(el.bbox),
                    )
                )
        return issues

    def _check_low_contrast(
        self,
        image_bgr: np.ndarray,
        interactive_elements: Sequence[DOMElementBox],
        ocr_regions: Sequence[OCRRegion],
        img_w: int,
        img_h: int,
    ) -> list[VisualIssue]:
        """Flag text and interactive controls with WCAG contrast ratio < 4.5:1."""
        issues: list[VisualIssue] = []
        checked_boxes: list[list[int]] = []

        # 1. Check interactive DOM elements that carry text (DOM text or OCR text)
        for el in interactive_elements:
            clamped = clamp_bbox(el.bbox, img_w, img_h)
            if clamped is None or clamped[2] < 8 or clamped[3] < 8:
                continue

            has_ocr = any(_ocr_overlaps_box(ocr.bbox, clamped) for ocr in ocr_regions)
            if not el.text.strip() and not has_ocr:
                continue

            x, y, w, h = clamped
            crop = image_bgr[y : y + h, x : x + w]
            ratio = estimate_wcag_contrast_ratio(crop)
            checked_boxes.append(clamped)

            if ratio < WCAG_MIN_CONTRAST_RATIO:
                label = el.text or el.aria_label or f"<{el.tag}>"
                issues.append(
                    VisualIssue(
                        severity="P1",
                        category="low_contrast",
                        description=(
                            f"Low contrast ({ratio:.2f}:1 < 4.5:1 WCAG threshold) on "
                            f"{el.element_type} '{label}', degrading OCR and visual grounding."
                        ),
                        bbox=clamped,
                    )
                )

        # 2. Check remaining OCR text regions not already evaluated via DOM controls
        for ocr in ocr_regions:
            clamped = clamp_bbox(ocr.bbox, img_w, img_h)
            if clamped is None or clamped[2] < 8 or clamped[3] < 8:
                continue

            already_checked = any(
                compute_iou(clamped, prev) >= 0.30 or _ocr_overlaps_box(clamped, prev)
                for prev in checked_boxes
            )
            if already_checked:
                continue

            x, y, w, h = clamped
            crop = image_bgr[y : y + h, x : x + w]
            ratio = estimate_wcag_contrast_ratio(crop)
            if ratio < WCAG_MIN_CONTRAST_RATIO:
                severity: Literal["P1", "P2"] = "P1" if ratio < 3.0 else "P2"
                issues.append(
                    VisualIssue(
                        severity=severity,
                        category="low_contrast",
                        description=(
                            f"Low contrast text '{ocr.text}' ({ratio:.2f}:1 < 4.5:1 WCAG "
                            "threshold) reduces legibility for vision-based agents."
                        ),
                        bbox=clamped,
                    )
                )

        return issues

    def _check_unlabeled_icon_buttons(
        self,
        interactive_elements: Sequence[DOMElementBox],
        ocr_regions: Sequence[OCRRegion],
        ui_contours: Sequence[list[int]],
    ) -> list[VisualIssue]:
        """Flag interactive buttons where zero OCR text is detected inside their bounding box."""
        issues: list[VisualIssue] = []

        for el in interactive_elements:
            if el.element_type != "button":
                continue
            _, _, w, h = el.bbox
            if w < 12 or h < 12:
                continue

            has_ocr_text = any(_ocr_overlaps_box(ocr.bbox, el.bbox) for ocr in ocr_regions)
            if has_ocr_text:
                continue

            has_contour = any(compute_iou(el.bbox, contour) >= 0.15 for contour in ui_contours)
            contour_note = " (salient icon contour detected)" if has_contour else ""

            if el.aria_label:
                severity: Literal["P1", "P2"] = "P2"
                detail = (
                    f"Icon-only button has zero visible OCR text{contour_note}; "
                    f"DOM aria-label '{el.aria_label}' exists, but pure vision agents "
                    "cannot read its intent from pixels."
                )
            else:
                severity = "P1"
                detail = (
                    f"Unlabeled icon-only button has zero visible OCR text and no "
                    f"aria-label{contour_note}, leaving vision agents unable to infer its action."
                )

            issues.append(
                VisualIssue(
                    severity=severity,
                    category="unlabeled_icon_button",
                    description=detail,
                    bbox=list(el.bbox),
                )
            )

        return issues


class VlmVisionAuditProvider(VisionAuditProvider):
    """Stubbed VLM grounding provider for future nvidia/LocateAnything-3B GPU inference."""

    mode: VisionMode = "vlm"

    def __init__(
        self,
        model_id: str = "nvidia/LocateAnything-3B",
        endpoint_url: str | None = None,
        device: str = "cuda",
    ) -> None:
        self.model_id = model_id
        self.endpoint_url = endpoint_url
        self.device = device

    def analyze(
        self,
        screenshot_bytes: bytes,
        dom_elements: Sequence[DOMElementBox],
    ) -> VisionAuditResult:
        raise NotImplementedError(
            f"VLM grounding provider ('{self.model_id}' on device='{self.device}') "
            "is a stub hook awaiting GPU inference integration. Use mode='fast' for "
            "CPU OpenCV + EasyOCR audits."
        )


def get_vision_provider(
    mode: VisionMode = "fast",
    *,
    ocr_fn: OCRCallable | None = None,
    vlm_model_id: str = "nvidia/LocateAnything-3B",
    vlm_endpoint_url: str | None = None,
) -> VisionAuditProvider:
    """Instantiate the requested vision audit provider."""
    if mode == "fast":
        return FastVisionAuditProvider(ocr_fn=ocr_fn)
    if mode == "vlm":
        return VlmVisionAuditProvider(
            model_id=vlm_model_id,
            endpoint_url=vlm_endpoint_url,
        )
    raise ValueError(f"Unsupported vision audit mode: {mode!r}")


def run_vision_audit(
    screenshot_bytes: bytes,
    dom_elements: Sequence[DOMElementBox],
    mode: VisionMode = "fast",
    *,
    ocr_fn: OCRCallable | None = None,
) -> VisionAuditResult:
    """Run a vision audit using the selected provider ('fast' by default)."""
    provider = get_vision_provider(mode=mode, ocr_fn=ocr_fn)
    return provider.analyze(screenshot_bytes=screenshot_bytes, dom_elements=dom_elements)
