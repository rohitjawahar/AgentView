"""Integration tests for the async Playwright crawler + vision audit pipeline."""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.services.crawler import crawl_page
from app.services.vision_audit import OCRRegion, decode_screenshot, run_vision_audit

TEST_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>AgentView Test Store</title>
  <style>
    body { margin: 0; font-family: Arial, sans-serif; background: #ffffff; color: #111827; }
    .hero { padding: 32px; }
    .low-contrast-btn {
      background: #f3f4f6;
      color: #c4c8cf;
      border: none;
      width: 180px;
      height: 44px;
      font-size: 16px;
      display: block;
      margin-bottom: 16px;
    }
    .tiny-link {
      display: inline-block;
      width: 18px;
      height: 18px;
      background: #111827;
      color: #ffffff;
      font-size: 10px;
      text-align: center;
      line-height: 18px;
      text-decoration: none;
    }
    .icon-btn {
      width: 44px;
      height: 44px;
      background: #1e293b;
      border: none;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      margin-left: 16px;
    }
    .icon-dot {
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: #ffffff;
    }
    .primary-cta {
      position: absolute;
      left: 32px;
      bottom: 30px;
      width: 200px;
      height: 52px;
      background: #0f766e;
      color: #ffffff;
      border: none;
      font-size: 16px;
      font-weight: bold;
      z-index: 1;
    }
    .cookie-banner {
      position: fixed;
      left: 0;
      right: 0;
      bottom: 0;
      height: 64px;
      background: #0f172a;
      color: #ffffff;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 24px;
      z-index: 999;
    }
    .cookie-accept {
      background: #2563eb;
      color: #ffffff;
      border: none;
      height: 40px;
      padding: 0 18px;
    }
  </style>
</head>
<body>
  <main class="hero">
    <h1>AgentView Test Product</h1>
    <button class="low-contrast-btn" id="btn-low">More Info</button>
    <a class="tiny-link" href="#details">i</a>
    <button class="icon-btn" id="btn-icon"><span class="icon-dot"></span></button>
    <input type="text" placeholder="Search products" style="display:block;margin-top:16px;height:36px;width:220px;" />
    <button class="primary-cta" id="btn-buy">Add to Cart</button>
  </main>
  <div class="cookie-banner" role="dialog" aria-modal="true">
    <span>We use cookies to personalize content.</span>
    <button class="cookie-accept" id="btn-accept">Accept</button>
  </div>
</body>
</html>
"""


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/llms.txt":
            body = b"# AgentView Test Store\n> Demo llms.txt\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = TEST_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


@pytest.fixture(scope="module")
def local_test_server() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_crawler_desktop_and_mobile_end_to_end(local_test_server: str) -> None:
    desktop_crawl = asyncio.run(
        crawl_page(f"{local_test_server}/", viewport="desktop", allow_localhost=True)
    )

    assert desktop_crawl.viewport == "desktop"
    assert desktop_crawl.robots_txt_status == 200
    assert desktop_crawl.robots_txt_exists is True
    assert desktop_crawl.llms_txt_status == 200
    assert desktop_crawl.llms_txt_exists is True
    assert "AgentView Test Product" in desktop_crawl.raw_html

    desktop_img = decode_screenshot(desktop_crawl.screenshot_bytes)
    assert desktop_img.shape[:2] == (900, 1440)

    element_types = {el.element_type for el in desktop_crawl.dom_elements}
    assert {"button", "link", "input", "overlay"}.issubset(element_types)

    overlays = [el for el in desktop_crawl.dom_elements if el.is_overlay]
    assert len(overlays) >= 1
    assert any(len(ov.contained_element_ids) >= 1 for ov in overlays)

    # Feed real Playwright output directly into vision_audit (with stubbed OCR for speed)
    def stub_ocr(_image):
        regions = []
        for el in desktop_crawl.dom_elements:
            if el.text and el.element_type == "button":
                regions.append(OCRRegion(text=el.text, confidence=0.95, bbox=el.bbox))
        return regions

    audit = run_vision_audit(
        desktop_crawl.screenshot_bytes,
        desktop_crawl.dom_elements,
        mode="fast",
        ocr_fn=stub_ocr,
    )
    found_categories = {issue.category for issue in audit.issues}
    assert "visual_occlusion" in found_categories
    assert "low_contrast" in found_categories
    assert "tiny_click_target" in found_categories
    assert "unlabeled_icon_button" in found_categories

    # Also verify mobile viewport (390x844)
    mobile_crawl = asyncio.run(
        crawl_page(f"{local_test_server}/", viewport="mobile", allow_localhost=True)
    )
    mobile_img = decode_screenshot(mobile_crawl.screenshot_bytes)
    assert mobile_img.shape[:2] == (844, 390)
