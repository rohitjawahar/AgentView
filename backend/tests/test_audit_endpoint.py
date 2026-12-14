"""End-to-end API tests for POST /api/audit."""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import vision_audit
from app.services.vision_audit import OCRRegion, decode_screenshot

AUDIT_FIXTURE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>PulseFlow AI — Agentic Analytics</title>
  <meta property="og:title" content="PulseFlow AI" />
  <meta property="og:description" content="Real-time analytics platform for autonomous workflows." />
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "SoftwareApplication",
    "name": "PulseFlow AI",
    "description": "Real-time analytics platform for autonomous workflows.",
    "applicationCategory": "BusinessApplication",
    "operatingSystem": "Web",
    "offers": {
      "@type": "Offer",
      "price": "49",
      "priceCurrency": "USD"
    }
  }
  </script>
  <style>
    body { margin: 0; font-family: Arial, sans-serif; background: #fff; color: #0f172a; }
    main { padding: 32px; }
    .cta { width: 180px; height: 48px; background: #0f172a; color: #fff; border: none; font-size: 16px; }
    .tiny { display: inline-block; width: 20px; height: 20px; background: #0f172a; color: #fff; text-align: center; }
  </style>
</head>
<body>
  <main>
    <h1>PulseFlow AI</h1>
    <p>Real-time analytics platform for autonomous workflows and product telemetry.</p>
    <button class="cta">Start Free Trial</button>
    <a class="tiny" href="/pricing">$</a>
    <section>
      <h2>Core Features</h2>
      <ul>
        <li>Automated funnel diagnostics across desktop and mobile viewports</li>
        <li>Sub-second anomaly alerts pushed directly to Slack and PagerDuty</li>
      </ul>
    </section>
    <section>
      <h2>Pricing</h2>
      <p>Team plans start at $49/month with unlimited dashboards.</p>
      <a href="/docs">Developer Docs</a>
    </section>
  </main>
</body>
</html>
"""


TALL_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8" /><title>Tall Product Page</title></head>
<body style="margin:0;height:4500px;background:#ffffff;font-family:Arial,sans-serif;">
  <main style="padding:32px;">
    <h1>Tall Product Page</h1>
    <p>Comprehensive platform overview with structured sections extending below the fold.</p>
    <button style="width:180px;height:48px;background:#0f172a;color:#fff;border:none;">Get Started</button>
    <section style="margin-top:1800px;">
      <h2>Pricing</h2>
      <p>Pro plan starts at $39/month with annual billing discounts.</p>
    </section>
  </main>
</body>
</html>
"""

WAF_BLOCKED_HTML = """<!DOCTYPE html>
<html lang="en">
<head><title>Just a moment...</title></head>
<body><h1>Verify you are human</h1><p>Access Denied - errors.edgesuite.net</p></body>
</html>
"""


class _AuditServerHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            ctype = "text/plain"
            status = 200
        elif self.path == "/llms.txt":
            body = b"Not Found"
            ctype = "text/plain"
            status = 404
        elif self.path == "/blocked":
            body = WAF_BLOCKED_HTML.encode("utf-8")
            ctype = "text/html; charset=utf-8"
            status = 403
        elif self.path == "/tall":
            body = TALL_PAGE_HTML.encode("utf-8")
            ctype = "text/html; charset=utf-8"
            status = 200
        else:
            body = AUDIT_FIXTURE_HTML.encode("utf-8")
            ctype = "text/html; charset=utf-8"
            status = 200

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


@pytest.fixture(scope="module")
def audit_fixture_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _AuditServerHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_post_api_audit_end_to_end(
    audit_fixture_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTVIEW_ALLOW_LOCALHOST", "1")
    # Stub EasyOCR inference for deterministic offline test speed while running real Playwright + OpenCV
    monkeypatch.setattr(
        vision_audit,
        "detect_ocr_regions",
        lambda _img: [OCRRegion(text="Start Free Trial", confidence=0.97, bbox=[40, 140, 140, 24])],
    )

    client = TestClient(app)
    response = client.post(
        "/api/audit",
        json={"url": f"{audit_fixture_url}/", "viewport": "desktop"},
    )

    assert response.status_code == 200
    data = response.json()

    assert 0 <= data["visual_score"] <= 100
    assert 0 <= data["comprehension_score"] <= 100
    assert data["overall_score"] == round(
        0.5 * data["visual_score"] + 0.5 * data["comprehension_score"]
    )

    # Verify both original and annotated screenshots are valid 1440x900 PNGs
    original_decoded = decode_screenshot(base64.b64decode(data["original_image_base64"]))
    assert original_decoded.shape[:2] == (900, 1440)
    decoded = decode_screenshot(base64.b64decode(data["annotated_image_base64"]))
    assert decoded.shape[:2] == (900, 1440)

    # Tiny 20x20 link should be flagged
    categories = {issue["category"] for issue in data["issues"]}
    assert "tiny_click_target" in categories

    # Verify all 3 generated artifacts
    artifacts = data["artifacts"]
    assert "# PulseFlow AI" in artifacts["llms_txt"]
    assert "## Value Proposition" in artifacts["markdown_mirror"]
    assert "$49/month" in artifacts["markdown_mirror"] or "49" in artifacts["markdown_mirror"]

    parsed_ld = json.loads(artifacts["json_ld_product"])
    assert parsed_ld["@type"] == "SoftwareApplication"
    assert parsed_ld["name"] == "PulseFlow AI"
    assert parsed_ld["offers"]["price"] == "49"
    assert parsed_ld["offers"]["priceCurrency"] == "USD"


def test_post_api_audit_flags_waf_blocked_page_with_zero_scores(
    audit_fixture_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTVIEW_ALLOW_LOCALHOST", "1")
    monkeypatch.setattr(vision_audit, "detect_ocr_regions", lambda _img: [])

    client = TestClient(app)
    response = client.post(
        "/api/audit",
        json={"url": f"{audit_fixture_url}/blocked", "viewport": "desktop"},
    )
    assert response.status_code == 200
    data = response.json()

    assert data["visual_score"] == 0
    assert data["comprehension_score"] == 0
    assert data["overall_score"] == 0
    assert any(
        issue["severity"] == "P0" and issue["category"] == "agent_blocked"
        for issue in data["issues"]
    )


def test_get_api_audit_stream_emits_progress_frames_and_cropped_full_page(
    audit_fixture_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTVIEW_ALLOW_LOCALHOST", "1")
    monkeypatch.setattr(
        vision_audit,
        "detect_ocr_regions",
        lambda _img: [OCRRegion(text="Get Started", confidence=0.97, bbox=[40, 140, 140, 24])],
    )

    client = TestClient(app)
    response = client.get(
        "/api/audit/stream",
        params={"url": f"{audit_fixture_url}/tall", "viewport": "desktop"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events: list[tuple[str, dict]] = []
    for chunk in response.text.strip().split("\n\n"):
        event_name = ""
        data_line = ""
        for line in chunk.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: "):].strip()
            elif line.startswith("data: "):
                data_line = line[len("data: "):].strip()
        if event_name and data_line:
            events.append((event_name, json.loads(data_line)))

    progress_events = [payload for name, payload in events if name == "progress"]
    complete_events = [payload for name, payload in events if name == "complete"]

    assert len(progress_events) >= 2
    assert any("frame_base64" in ev and len(ev["frame_base64"]) > 100 for ev in progress_events)
    assert len(complete_events) == 1

    final_payload = complete_events[0]
    assert 0 <= final_payload["overall_score"] <= 100
    assert "artifacts" in final_payload

    # Tall 4500px page must be cropped cleanly to the 3600px full-page cap
    full_img = decode_screenshot(base64.b64decode(final_payload["original_image_base64"]))
    assert full_img.shape[:2] == (3600, 1440)
