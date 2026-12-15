"""Vision auditing service for detecting AI agent navigation blockers on screenshots."""

from __future__ import annotations

import base64
import logging
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Literal, Sequence

import cv2
import numpy as np

from app.schemas import VisualIssue
from app.services.crawler import DOMElementBox, detect_bot_block
from app.services.security import sanitize_untrusted_text

logger = logging.getLogger(__name__)

VisionMode = Literal["fast", "vlm"]

WCAG_MIN_CONTRAST_RATIO = 4.5
MIN_CLICK_TARGET_PX = 32
OCCLUSION_OVERLAP_THRESHOLD = 0.20

SEVERITY_COLORS_BGR: dict[Literal["P0", "P1", "P2"], tuple[int, int, int]] = {
    "P0": (48, 48, 239),   # Red
    "P1": (11, 158, 245),  # Amber
    "P2": (246, 130, 59),  # Blue
}
SEVERITY_PENALTIES: dict[Literal["P0", "P1", "P2"], int] = {"P0": 22, "P1": 9, "P2": 4}
_ALLOWED_FALLBACK_TAGS = frozenset(
    {"a", "button", "input", "select", "textarea", "div", "span", "label", "img", "dialog", "summary"}
)


def _safe_single_line(text: str | None) -> str:
    return " ".join(sanitize_untrusted_text(text).splitlines()).strip()[:200]


def _safe_element_label(el: DOMElementBox) -> str:
    text = _safe_single_line(el.text)
    if text:
        return text
    aria = _safe_single_line(el.aria_label)
    if aria:
        return aria
    tag = (el.tag or "").strip().lower()
    return f"<{tag}>" if tag in _ALLOWED_FALLBACK_TAGS else "element"


@dataclass
class OCRRegion:
    text: str
    confidence: float
    bbox: list[int]


@dataclass
class VisionAuditResult:
    visual_score: int
    annotated_image_base64: str
    issues: list[VisualIssue] = field(default_factory=list)
    ocr_regions: list[OCRRegion] = field(default_factory=list)
    ui_contours: list[list[int]] = field(default_factory=list)
    provider: VisionMode = "fast"


OCRCallable = Callable[[np.ndarray], list[OCRRegion]]

_easyocr_reader = None
_easyocr_device: Literal["cuda", "cpu"] | None = None
_easyocr_lock = threading.Lock()


def _detect_cuda_available() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _get_easyocr_reader():
    global _easyocr_reader, _easyocr_device
    if _easyocr_reader is None:
        with _easyocr_lock:
            if _easyocr_reader is None:
                import easyocr

                use_gpu = _detect_cuda_available()
                if use_gpu:
                    try:
                        _easyocr_reader = easyocr.Reader(["en"], gpu=True, verbose=False)
                        _easyocr_device = "cuda"
                    except Exception as exc:
                        logger.warning(
                            "EasyOCR CUDA initialization failed (%s); falling back to CPU.",
                            exc,
                        )
                        _easyocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
                        _easyocr_device = "cpu"
                else:
                    _easyocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
                    _easyocr_device = "cpu"

                logger.info("EasyOCR initialized on device=%s", _easyocr_device)
    return _easyocr_reader


def decode_screenshot(screenshot_bytes: bytes) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(screenshot_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Unable to decode screenshot bytes into an image.")
    return image


def clamp_bbox(bbox: Sequence[int], img_w: int, img_h: int) -> list[int] | None:
    x, y, w, h = (int(v) for v in bbox[:4])
    x1, y1 = max(0, min(img_w, x)), max(0, min(img_h, y))
    x2, y2 = max(0, min(img_w, x + w)), max(0, min(img_h, y + h))
    return [x1, y1, x2 - x1, y2 - y1] if x2 > x1 and y2 > y1 else None


def compute_box_intersection(a: Sequence[int], b: Sequence[int]) -> int:
    ix = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    iy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return int(ix * iy) if ix > 0 and iy > 0 else 0


def compute_iou(a: Sequence[int], b: Sequence[int]) -> float:
    inter = compute_box_intersection(a, b)
    if inter <= 0:
        return 0.0
    union = max(0, a[2]) * max(0, a[3]) + max(0, b[2]) * max(0, b[3]) - inter
    return float(inter / union) if union > 0 else 0.0


def compute_overlap_ratio(target_box: Sequence[int], overlay_box: Sequence[int]) -> float:
    area = max(0, target_box[2]) * max(0, target_box[3])
    return float(compute_box_intersection(target_box, overlay_box) / area) if area > 0 else 0.0


def estimate_wcag_contrast_ratio(crop_bgr: np.ndarray) -> float:
    """Estimate foreground/background WCAG 2.1 contrast ratio via Otsu luminance split."""
    if crop_bgr.size == 0:
        return 1.0

    h, w = crop_bgr.shape[:2]
    if w >= 12 and h >= 12:
        ix, iy = min(2, w // 10), min(2, h // 10)
        if ix > 0 and iy > 0:
            crop_bgr = crop_bgr[iy : h - iy, ix : w - ix]

    rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB).astype(np.float64) / 255.0
    linear = np.where(rgb <= 0.03928, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    lum = 0.2126 * linear[:, :, 0] + 0.7152 * linear[:, :, 1] + 0.0722 * linear[:, :, 2]
    lum_u8 = np.clip(np.round(lum * 255.0), 0, 255).astype(np.uint8)

    if int(lum_u8.max()) - int(lum_u8.min()) <= 1:
        return 1.0

    thresh, _ = cv2.threshold(lum_u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    dark, light = lum[lum_u8 <= thresh], lum[lum_u8 > thresh]
    if dark.size == 0 or light.size == 0:
        return 1.0

    return float((np.percentile(light, 80) + 0.05) / (np.percentile(dark, 20) + 0.05))


def detect_ui_contours(image_bgr: np.ndarray) -> list[list[int]]:
    img_h, img_w = image_bgr.shape[:2]
    edges = cv2.Canny(cv2.GaussianBlur(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY), (3, 3), 0), 50, 150)
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    return [
        [int(x), int(y), int(w), int(h)]
        for x, y, w, h in (cv2.boundingRect(c) for c in contours)
        if w >= 16 and h >= 16 and w * h >= 256 and not (w > img_w * 0.95 and h > img_h * 0.95)
    ]


def detect_ocr_regions(image_bgr: np.ndarray, min_confidence: float = 0.25) -> list[OCRRegion]:
    img_h, img_w = image_bgr.shape[:2]
    raw_results = _get_easyocr_reader().readtext(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))

    regions: list[OCRRegion] = []
    for quad, text, conf in raw_results:
        cleaned = _safe_single_line(str(text))
        confidence = float(conf)
        if not cleaned or confidence < min_confidence:
            continue
        xs = [int(round(pt[0])) for pt in quad]
        ys = [int(round(pt[1])) for pt in quad]
        clamped = clamp_bbox([min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)], img_w, img_h)
        if clamped:
            regions.append(OCRRegion(text=cleaned, confidence=min(1.0, max(0.0, confidence)), bbox=clamped))
    return regions


def _ocr_overlaps_box(ocr_box: Sequence[int], target_box: Sequence[int]) -> bool:
    ox, oy, ow, oh = ocr_box
    tx, ty, tw, th = target_box
    if (tx - 2) <= (ox + ow / 2.0) <= (tx + tw + 2) and (ty - 2) <= (oy + oh / 2.0) <= (ty + th + 2):
        return True
    inter = compute_box_intersection(ocr_box, target_box)
    return (inter / max(1, ow * oh)) >= 0.30 or (inter / max(1, tw * th)) >= 0.15


def annotate_screenshot(image_bgr: np.ndarray, issues: Sequence[VisualIssue]) -> str:
    """Draw color-coded P0/P1/P2 bounding boxes and labels, returning base64 PNG."""
    canvas = image_bgr.copy()
    img_h, img_w = canvas.shape[:2]
    draw_order = {"P2": 0, "P1": 1, "P0": 2}

    for issue in sorted(issues, key=lambda i: draw_order[i.severity]):
        clamped = clamp_bbox(issue.bbox, img_w, img_h)
        if clamped is None:
            continue
        x, y, w, h = clamped
        color = SEVERITY_COLORS_BGR[issue.severity]
        text_color = (15, 23, 42) if issue.severity == "P1" else (255, 255, 255)

        overlay = canvas.copy()
        cv2.rectangle(overlay, (x, y), (x + w, y + h), color, -1)
        cv2.addWeighted(overlay, 0.14, canvas, 0.86, 0, canvas)
        cv2.rectangle(canvas, (x, y), (x + w, y + h), color, 2)

        label = f"{issue.severity} {issue.category}"
        (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        pill_w, pill_h = tw + 10, th + baseline + 8
        px1 = max(0, min(img_w - pill_w, x))
        py1 = y - pill_h - 2 if y - pill_h - 2 >= 0 else min(max(0, y + 2), max(0, img_h - pill_h))
        cv2.rectangle(canvas, (px1, py1), (min(img_w, px1 + pill_w), min(img_h, py1 + pill_h)), color, -1)
        cv2.putText(
            canvas, label, (px1 + 5, min(img_h, py1 + pill_h) - baseline - 3),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, text_color, 1, cv2.LINE_AA,
        )

    ok, encoded = cv2.imencode(".png", canvas)
    if not ok:
        raise RuntimeError("Failed to encode annotated screenshot to PNG.")
    return base64.b64encode(encoded.tobytes()).decode("ascii")


class VisionAuditProvider(ABC):
    mode: VisionMode

    @abstractmethod
    def analyze(
        self,
        screenshot_bytes: bytes,
        dom_elements: Sequence[DOMElementBox],
        *,
        status_code: int | None = None,
        html: str | None = None,
        blocked_reason: str | None = None,
    ) -> VisionAuditResult: ...


class FastVisionAuditProvider(VisionAuditProvider):
    """CPU-friendly vision auditor backed by OpenCV contours and EasyOCR."""

    mode: VisionMode = "fast"

    def __init__(self, ocr_fn: OCRCallable | None = None) -> None:
        self._ocr_fn = ocr_fn or detect_ocr_regions

    def analyze(
        self,
        screenshot_bytes: bytes,
        dom_elements: Sequence[DOMElementBox],
        *,
        status_code: int | None = None,
        html: str | None = None,
        blocked_reason: str | None = None,
    ) -> VisionAuditResult:
        image_bgr = decode_screenshot(screenshot_bytes)
        img_h, img_w = image_bgr.shape[:2]

        reason = blocked_reason or detect_bot_block(status_code, html)
        if reason:
            blocked_issue = VisualIssue(
                severity="P0",
                category="agent_blocked",
                description=(
                    f"This site blocks automated/AI browser agents ({reason}). "
                    "Vision agents cannot render or navigate page content."
                ),
                bbox=[0, 0, img_w, min(img_h, 900)],
            )
            return VisionAuditResult(
                visual_score=0,
                annotated_image_base64=annotate_screenshot(image_bgr, [blocked_issue]),
                issues=[blocked_issue],
                provider=self.mode,
            )

        ui_contours = detect_ui_contours(image_bgr)
        ocr_regions = self._ocr_fn(image_bgr)

        interactive = [el for el in dom_elements if el.element_type in {"button", "link", "input"}]
        overlays = [el for el in dom_elements if el.is_overlay or el.element_type == "overlay"]
        issues: list[VisualIssue] = []

        # 1. Visual occlusion: sticky/modal overlays blocking > 20% of primary buttons/CTAs
        for target in (el for el in interactive if el.is_primary_cta or el.element_type == "button"):
            best = max(
                (
                    (compute_overlap_ratio(target.bbox, ov.bbox), compute_iou(target.bbox, ov.bbox))
                    for ov in overlays
                    if target.element_id not in ov.contained_element_ids and target.z_index <= ov.z_index
                ),
                default=(0.0, 0.0),
            )
            if best[0] > OCCLUSION_OVERLAP_THRESHOLD:
                label = _safe_element_label(target)
                issues.append(
                    VisualIssue(
                        severity="P0",
                        category="visual_occlusion",
                        description=(
                            f"Sticky/modal overlay blocks {best[0] * 100:.0f}% of primary "
                            f"CTA '{label}' (IoU={best[1]:.2f}), preventing reliable clicks."
                        ),
                        bbox=list(target.bbox),
                    )
                )

        # 2. Tiny click targets (< 32x32 px) + 3. Low contrast (< 4.5:1) + 4. Unlabeled icon buttons
        checked_contrast_boxes: list[list[int]] = []
        for el in interactive:
            _, _, w, h = el.bbox
            label = _safe_element_label(el)
            safe_aria = _safe_single_line(el.aria_label)

            if w < MIN_CLICK_TARGET_PX or h < MIN_CLICK_TARGET_PX:
                sev: Literal["P1", "P2"] = "P1" if (w < 24 or h < 24 or el.element_type in {"button", "input"}) else "P2"
                issues.append(
                    VisualIssue(
                        severity=sev,
                        category="tiny_click_target",
                        description=(
                            f"Interactive {el.element_type} '{label}' is {w}x{h}px "
                            f"(minimum {MIN_CLICK_TARGET_PX}x{MIN_CLICK_TARGET_PX}px recommended)."
                        ),
                        bbox=list(el.bbox),
                    )
                )

            clamped = clamp_bbox(el.bbox, img_w, img_h)
            has_ocr = clamped is not None and any(_ocr_overlaps_box(r.bbox, clamped) for r in ocr_regions)

            if clamped and clamped[2] >= 8 and clamped[3] >= 8 and (el.text.strip() or has_ocr):
                cx, cy, cw, ch = clamped
                ratio = estimate_wcag_contrast_ratio(image_bgr[cy : cy + ch, cx : cx + cw])
                checked_contrast_boxes.append(clamped)
                if ratio < WCAG_MIN_CONTRAST_RATIO:
                    issues.append(
                        VisualIssue(
                            severity="P1",
                            category="low_contrast",
                            description=f"Low contrast ({ratio:.2f}:1 < 4.5:1 WCAG) on {el.element_type} '{label}'.",
                            bbox=clamped,
                        )
                    )

            safe_tag = (el.tag or "").strip().lower()
            safe_text = _safe_single_line(el.text)
            has_accessible_label = bool(el.has_accessible_label or safe_aria)

            if el.element_type == "input" and w >= 12 and h >= 12:
                if not has_accessible_label:
                    tag_display = (
                        f"<{safe_tag}>" if safe_tag in {"input", "select", "textarea"} else "form input"
                    )
                    issues.append(
                        VisualIssue(
                            severity="P1",
                            category="unlabeled_icon_button",
                            description=(
                                f"Unlabeled {tag_display} lacks a <label>, aria-label, or aria-labelledby."
                            ),
                            bbox=list(el.bbox),
                        )
                    )
            elif el.element_type == "button" and w >= 12 and h >= 12 and not has_ocr:
                has_contour = any(compute_iou(el.bbox, c) >= 0.15 for c in ui_contours)
                note = " (salient icon contour detected)" if has_contour else ""
                if safe_tag in {"div", "span"}:
                    if not safe_text:
                        if has_accessible_label:
                            issues.append(
                                VisualIssue(
                                    severity="P2",
                                    category="unlabeled_icon_button",
                                    description=(
                                        f"Clickable non-semantic <{safe_tag}> has zero visible OCR text{note}"
                                        + (
                                            f"; accessible label '{safe_aria}' exists."
                                            if safe_aria
                                            else "; accessible label exists."
                                        )
                                    ),
                                    bbox=list(el.bbox),
                                )
                            )
                        else:
                            issues.append(
                                VisualIssue(
                                    severity="P1",
                                    category="unlabeled_icon_button",
                                    description=(
                                        f"Clickable non-semantic <{safe_tag}> has zero visible OCR text{note} "
                                        "and lacks an accessible name (add aria-label, aria-labelledby, or visible text)."
                                    ),
                                    bbox=list(el.bbox),
                                )
                            )
                else:
                    issues.append(
                        VisualIssue(
                            severity="P2" if has_accessible_label else "P1",
                            category="unlabeled_icon_button",
                            description=(
                                f"Icon-only button has zero visible OCR text{note}"
                                + (
                                    f"; DOM aria-label '{safe_aria}' exists."
                                    if safe_aria
                                    else "; accessible label exists."
                                    if has_accessible_label
                                    else " and no aria-label."
                                )
                            ),
                            bbox=list(el.bbox),
                        )
                    )

        # Remaining OCR text regions not already checked via interactive DOM boxes
        for ocr in ocr_regions:
            clamped = clamp_bbox(ocr.bbox, img_w, img_h)
            if not clamped or clamped[2] < 8 or clamped[3] < 8:
                continue
            if any(compute_iou(clamped, prev) >= 0.30 or _ocr_overlaps_box(clamped, prev) for prev in checked_contrast_boxes):
                continue
            cx, cy, cw, ch = clamped
            ratio = estimate_wcag_contrast_ratio(image_bgr[cy : cy + ch, cx : cx + cw])
            if ratio < WCAG_MIN_CONTRAST_RATIO:
                safe_ocr_text = _safe_single_line(ocr.text) or "text"
                issues.append(
                    VisualIssue(
                        severity="P1" if ratio < 3.0 else "P2",
                        category="low_contrast",
                        description=f"Low contrast text '{safe_ocr_text}' ({ratio:.2f}:1 < 4.5:1 WCAG).",
                        bbox=clamped,
                    )
                )

        priority = {"P0": 0, "P1": 1, "P2": 2}
        issues.sort(key=lambda i: (priority[i.severity], i.category))
        visual_score = max(0, min(100, 100 - sum(SEVERITY_PENALTIES[i.severity] for i in issues)))

        return VisionAuditResult(
            visual_score=visual_score,
            annotated_image_base64=annotate_screenshot(image_bgr, issues),
            issues=issues,
            ocr_regions=ocr_regions,
            ui_contours=ui_contours,
            provider=self.mode,
        )


class VlmVisionAuditProvider(VisionAuditProvider):
    """Stubbed VLM grounding hook for future nvidia/LocateAnything-3B GPU inference."""

    mode: VisionMode = "vlm"

    def __init__(self, model_id: str = "nvidia/LocateAnything-3B", device: str = "cuda") -> None:
        self.model_id = model_id
        self.device = device

    def analyze(
        self,
        screenshot_bytes: bytes,
        dom_elements: Sequence[DOMElementBox],
        *,
        status_code: int | None = None,
        html: str | None = None,
        blocked_reason: str | None = None,
    ) -> VisionAuditResult:
        raise NotImplementedError(
            f"VLM grounding provider ('{self.model_id}' on '{self.device}') is not yet enabled; use mode='fast'."
        )


def get_vision_provider(
    mode: VisionMode = "fast",
    *,
    ocr_fn: OCRCallable | None = None,
) -> VisionAuditProvider:
    if mode == "fast":
        return FastVisionAuditProvider(ocr_fn=ocr_fn)
    if mode == "vlm":
        return VlmVisionAuditProvider()
    raise ValueError(f"Unsupported vision audit mode: {mode!r}")


def run_vision_audit(
    screenshot_bytes: bytes,
    dom_elements: Sequence[DOMElementBox],
    mode: VisionMode = "fast",
    *,
    ocr_fn: OCRCallable | None = None,
    status_code: int | None = None,
    html: str | None = None,
    blocked_reason: str | None = None,
) -> VisionAuditResult:
    return get_vision_provider(mode=mode, ocr_fn=ocr_fn).analyze(
        screenshot_bytes,
        dom_elements,
        status_code=status_code,
        html=html,
        blocked_reason=blocked_reason,
    )
