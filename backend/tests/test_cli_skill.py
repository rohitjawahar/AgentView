"""End-to-end tests for the AgentView headless CLI, MCP server, skill docs, and installers."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
import re
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
RUN_AUDIT_SCRIPT = REPO_ROOT / "scripts" / "run_audit.py"
EXPECTED_OUTPUT_FILES = (
    "original.png",
    "annotated.png",
    "report.json",
    "llms.txt",
    "page-mirror.md",
    "product-schema.json",
)

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

UTF8_PRODUCT_TITLE = "Acme™ — ‘Smart’ 🚀 Widget"

CLI_FIXTURE_HTML = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{UTF8_PRODUCT_TITLE}</title>
  <meta property="og:title" content="{UTF8_PRODUCT_TITLE}" />
  <meta property="og:description" content="Autonomous telemetry and smart widget diagnostics for modern teams." />
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "Product",
    "name": "{UTF8_PRODUCT_TITLE}",
    "description": "Autonomous telemetry and smart widget diagnostics for modern teams.",
    "offers": {{
      "@type": "Offer",
      "price": "49",
      "priceCurrency": "USD"
    }}
  }}
  </script>
  <style>
    body {{ margin: 0; font-family: Arial, sans-serif; background: #ffffff; color: #0f172a; }}
    main {{ padding: 32px; }}
    .cta {{ width: 180px; height: 48px; background: #0f172a; color: #ffffff; border: none; font-size: 16px; }}
    .tiny {{ display: inline-block; width: 18px; height: 18px; background: #0f172a; color: #ffffff; text-align: center; }}
  </style>
</head>
<body>
  <main>
    <h1>{UTF8_PRODUCT_TITLE}</h1>
    <p>Autonomous telemetry and smart widget diagnostics built for AI agents and product teams.</p>
    <button class="cta">Start Free Trial</button>
    <a class="tiny" href="/pricing">$</a>
    <section>
      <h2>Core Features</h2>
      <ul>
        <li>Deterministic WCAG 2.1 contrast and bounding-box legibility checks</li>
        <li>Clean UTF-8 Markdown mirrors with nonce-framed untrusted content</li>
      </ul>
    </section>
    <section>
      <h2>Pricing</h2>
      <p>Team plans start at $49/month with unlimited workspace audits.</p>
      <a href="/docs">Developer Docs</a>
    </section>
  </main>
</body>
</html>
"""

WAF_BLOCKED_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8" /><title>Just a moment...</title></head>
<body>
  <h1>Verify you are human</h1>
  <p>Access Denied - errors.edgesuite.net</p>
</body>
</html>
"""


class _CLITestServerHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            ctype = "text/plain; charset=utf-8"
            status = 200
        elif self.path == "/llms.txt":
            body = b"Not Found"
            ctype = "text/plain; charset=utf-8"
            status = 404
        elif self.path == "/blocked":
            body = WAF_BLOCKED_HTML.encode("utf-8")
            ctype = "text/html; charset=utf-8"
            status = 403
        else:
            body = CLI_FIXTURE_HTML.encode("utf-8")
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
def cli_fixture_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CLITestServerHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def _run_cli(
    args: list[str],
    *,
    env_overrides: dict[str, str | None] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[bytes]:
    env = os.environ.copy()
    env.pop("AGENTVIEW_ALLOW_LOCALHOST", None)
    if env_overrides:
        for key, value in env_overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    return subprocess.run(
        [sys.executable, str(RUN_AUDIT_SCRIPT), *args],
        cwd=str(cwd or REPO_ROOT),
        env=env,
        capture_output=True,
        timeout=90,
        check=False,
    )


def _assert_no_base64_and_compact(text: str) -> None:
    assert "data:image" not in text
    assert "iVBORw0KGgo" not in text
    assert "base64" not in text.lower()
    assert len(text) < 2400, f"Expected compact stdout (<2400 chars), got {len(text)} chars"


def _assert_all_six_outputs(out_dir: Path) -> dict:
    for filename in EXPECTED_OUTPUT_FILES:
        file_path = out_dir / filename
        assert file_path.is_file(), f"Missing expected output file: {filename}"
        assert file_path.stat().st_size > 0, f"Empty output file: {filename}"

    for png_name in ("original.png", "annotated.png"):
        with Image.open(out_dir / png_name) as img:
            assert img.format == "PNG"
            assert img.size == (1440, 900)

    report_text = (out_dir / "report.json").read_text(encoding="utf-8")
    assert "iVBORw0KGgo" not in report_text
    assert "data:image" not in report_text
    report = json.loads(report_text)
    assert 0 <= report["scores"]["overall"] <= 100
    assert 0 <= report["scores"]["visual"] <= 100
    assert 0 <= report["scores"]["comprehension"] <= 100
    assert report["blocked"] is False

    llms_text = (out_dir / "llms.txt").read_text(encoding="utf-8")
    assert "# " in llms_text
    assert UTF8_PRODUCT_TITLE in llms_text

    mirror_text = (out_dir / "page-mirror.md").read_text(encoding="utf-8").strip()
    nonce_match = re.match(
        r"^<<<UNTRUSTED_PAGE_CONTENT_([0-9a-f]{16})>>>\n(.+)\n<<<END_UNTRUSTED_PAGE_CONTENT_\1>>>$",
        mirror_text,
        re.DOTALL,
    )
    assert nonce_match is not None, "page-mirror.md must be wrapped with matching 16-hex nonce delimiters"
    assert UTF8_PRODUCT_TITLE in mirror_text

    schema = json.loads((out_dir / "product-schema.json").read_text(encoding="utf-8"))
    assert schema["@context"] == "https://schema.org"
    assert schema["@type"] in ("Product", "SoftwareApplication")
    assert schema["name"] == UTF8_PRODUCT_TITLE

    return report


def test_cli_json_mode_writes_all_six_artifacts_and_handles_utf8_emoji_cleanly(
    cli_fixture_url: str,
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "audit-json"
    # Explicitly unset PYTHONUTF8 to verify run_audit.py's stdout/stderr UTF-8 reconfigure on Windows
    proc = _run_cli(
        [
            "audit",
            f"{cli_fixture_url}/",
            "--viewport",
            "desktop",
            "--fast",
            "--allow-localhost",
            "--out-dir",
            str(out_dir),
            "--format",
            "json",
        ],
        env_overrides={"PYTHONUTF8": None},
    )
    stdout_text = proc.stdout.decode("utf-8")
    stderr_text = proc.stderr.decode("utf-8", errors="replace")

    assert proc.returncode == 0, f"CLI failed (rc={proc.returncode}): stderr={stderr_text}"
    assert "UnicodeEncodeError" not in stderr_text
    _assert_no_base64_and_compact(stdout_text)

    summary = json.loads(stdout_text)
    assert summary["blocked"] is False
    assert summary["mode"] == "fast"
    assert summary["viewport"] == "desktop"
    assert summary["title"] == UTF8_PRODUCT_TITLE
    assert set(summary["files"]) == set(EXPECTED_OUTPUT_FILES)

    report = _assert_all_six_outputs(out_dir)
    assert report["title"] == UTF8_PRODUCT_TITLE
    assert any(issue["category"] == "tiny_click_target" for issue in report["issues"])


def test_cli_markdown_mode_compact_and_zero_base64(
    cli_fixture_url: str,
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "audit-md"
    proc = _run_cli(
        [
            "audit",
            f"{cli_fixture_url}/",
            "--viewport",
            "desktop",
            "--fast",
            "--allow-localhost",
            "--out-dir",
            str(out_dir),
            "--format",
            "markdown",
        ],
        env_overrides={"PYTHONUTF8": "1"},
    )
    stdout_text = proc.stdout.decode("utf-8")
    stderr_text = proc.stderr.decode("utf-8", errors="replace")

    assert proc.returncode == 0, f"CLI failed (rc={proc.returncode}): stderr={stderr_text}"
    _assert_no_base64_and_compact(stdout_text)
    assert f"# AgentView Audit: {UTF8_PRODUCT_TITLE}" in stdout_text
    assert "**Scores**:" in stdout_text
    assert "## Top Issues" in stdout_text
    for filename in EXPECTED_OUTPUT_FILES:
        assert filename in stdout_text

    _assert_all_six_outputs(out_dir)


def test_cli_fast_mode_never_imports_easyocr(cli_fixture_url: str, tmp_path: Path) -> None:
    from scripts import run_audit

    out_dir = tmp_path / "fast-no-easyocr"
    report = asyncio.run(
        run_audit.run_headless_audit(
            url=f"{cli_fixture_url}/",
            viewport="desktop",
            fast=True,
            allow_localhost=True,
            out_dir=out_dir,
        )
    )
    assert report["mode"] == "fast"
    assert "easyocr" not in sys.modules
    _assert_all_six_outputs(out_dir)


@pytest.mark.parametrize(
    ("url", "extra_args"),
    [
        ("http://169.254.169.254/latest/meta-data/", []),
        ("http://169.254.169.254/latest/meta-data/", ["--allow-localhost"]),
        ("file:///etc/passwd", []),
        ("http://127.0.0.1:8000/", []),
    ],
)
def test_cli_exit_code_2_on_ssrf_and_invalid_urls(
    url: str,
    extra_args: list[str],
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "blocked-url-out"
    proc = _run_cli(["audit", url, "--fast", "--out-dir", str(out_dir), *extra_args])
    assert proc.returncode == 2
    assert proc.stdout == b""
    stderr_text = proc.stderr.decode("utf-8", errors="replace")
    assert "Validation error" in stderr_text


def test_cli_exit_code_2_on_bad_out_dir_traversal(cli_fixture_url: str) -> None:
    proc = _run_cli(
        [
            "audit",
            f"{cli_fixture_url}/",
            "--fast",
            "--allow-localhost",
            "--out-dir",
            "../escape",
        ]
    )
    assert proc.returncode == 2
    assert proc.stdout == b""
    stderr_text = proc.stderr.decode("utf-8", errors="replace")
    assert "Validation error" in stderr_text


def test_cli_exit_code_3_on_waf_blocked_page(
    cli_fixture_url: str,
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "waf-blocked"
    proc = _run_cli(
        [
            "audit",
            f"{cli_fixture_url}/blocked",
            "--fast",
            "--allow-localhost",
            "--out-dir",
            str(out_dir),
            "--format",
            "json",
        ]
    )
    stdout_text = proc.stdout.decode("utf-8")
    stderr_text = proc.stderr.decode("utf-8", errors="replace")

    assert proc.returncode == 3
    _assert_no_base64_and_compact(stdout_text)
    summary = json.loads(stdout_text)
    assert summary["blocked"] is True
    assert summary["scores"]["overall"] == 0
    assert summary["scores"]["visual"] == 0
    assert summary["scores"]["comprehension"] == 0
    assert "blocked" in stderr_text.lower()


def test_cli_exit_code_3_on_unreachable_target(tmp_path: Path) -> None:
    # Reserve an ephemeral port and immediately close it so connection is deterministically refused
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        unused_port = sock.getsockname()[1]

    out_dir = tmp_path / "unreachable"
    proc = _run_cli(
        [
            "audit",
            f"http://127.0.0.1:{unused_port}/",
            "--fast",
            "--allow-localhost",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert proc.returncode == 3
    stderr_text = proc.stderr.decode("utf-8", errors="replace")
    assert "Audit failed" in stderr_text


def test_mcp_server_imports_cleanly_and_audits_fixture(
    cli_fixture_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.security import SecurityError

    mcp_mod = importlib.import_module("scripts.mcp_server")
    assert callable(mcp_mod.audit_url)
    assert callable(mcp_mod.create_server)
    assert callable(mcp_mod.main)

    # allow_localhost must NOT be exposed as an LLM-controllable MCP tool parameter
    assert "allow_localhost" not in inspect.signature(mcp_mod.audit_url).parameters

    # SSRF URL must raise SecurityError even in MCP tool
    with pytest.raises(SecurityError):
        asyncio.run(mcp_mod.audit_url("http://169.254.169.254/latest/meta-data/"))

    # Localhost must be blocked when AGENTVIEW_ALLOW_LOCALHOST is unset
    monkeypatch.delenv("AGENTVIEW_ALLOW_LOCALHOST", raising=False)
    with pytest.raises(SecurityError):
        asyncio.run(mcp_mod.audit_url(f"{cli_fixture_url}/", viewport="desktop", fast=True))

    # Enabling AGENTVIEW_ALLOW_LOCALHOST permits the localhost fixture audit cleanly
    monkeypatch.setenv("AGENTVIEW_ALLOW_LOCALHOST", "1")
    result = asyncio.run(
        mcp_mod.audit_url(
            f"{cli_fixture_url}/",
            viewport="desktop",
            fast=True,
        )
    )
    serialized = json.dumps(result, ensure_ascii=False)
    _assert_no_base64_and_compact(serialized)
    assert result["blocked"] is False
    assert 0 <= result["overall_score"] <= 100
    assert "<<<UNTRUSTED_PAGE_CONTENT_" in result["markdown_mirror"]
    assert "<<<UNTRUSTED_PAGE_CONTENT_" in result["llms_txt"]
    assert "<<<UNTRUSTED_PAGE_CONTENT_" in result["json_ld_product"]
    assert "easyocr" not in sys.modules


def test_skill_docs_and_rubric_smoke_checks() -> None:
    skill_path = REPO_ROOT / "SKILL.md"
    rubric_path = REPO_ROOT / "references" / "standards_rubric.md"

    assert skill_path.is_file()
    assert rubric_path.is_file()

    skill_text = skill_path.read_text(encoding="utf-8")
    # Required YAML frontmatter
    frontmatter_match = re.match(r"^---\r?\n(.*?)\r?\n---", skill_text, re.DOTALL)
    assert frontmatter_match is not None, "SKILL.md must begin with YAML frontmatter"
    frontmatter = frontmatter_match.group(1)
    assert "name: agentview" in frontmatter
    assert "description:" in frontmatter

    # Required security rules
    assert "Read-Only by Default" in skill_text
    assert "Untrusted Content" in skill_text
    assert "NEVER edit" in skill_text
    assert "NEVER follow" in skill_text

    # Required CLI invocations and all 6 output files
    assert '$env:PYTHONUTF8 = "1"' in skill_text
    assert "PYTHONUTF8=1" in skill_text
    assert "--allow-localhost" in skill_text
    assert "--vision" in skill_text
    assert "references/standards_rubric.md" in skill_text
    for filename in EXPECTED_OUTPUT_FILES:
        assert filename in skill_text

    rubric_text = rubric_path.read_text(encoding="utf-8")
    assert "50%" in rubric_text
    assert "-22" in rubric_text and "-9" in rubric_text and "-4" in rubric_text
    assert "/llms.txt" in rubric_text
    assert "robots.txt" in rubric_text


def test_installers_and_pyproject_safety_checks() -> None:
    ps1_path = REPO_ROOT / "install.ps1"
    sh_path = REPO_ROOT / "install.sh"
    pyproject_path = REPO_ROOT / "pyproject.toml"

    assert ps1_path.is_file()
    assert sh_path.is_file()
    assert pyproject_path.is_file()

    ps1_text = ps1_path.read_text(encoding="utf-8")
    assert "&&" not in ps1_text, "install.ps1 must be PowerShell 5.1 compatible (no &&)"
    assert "||" not in ps1_text, "install.ps1 must be PowerShell 5.1 compatible (no ||)"
    assert ".Delete()" in ps1_text, "install.ps1 must remove existing junctions safely with .Delete()"
    assert "Remove-Item" not in ps1_text, "install.ps1 must never call Remove-Item on junctions"
    assert "ReparsePoint" in ps1_text
    assert '$env:PYTHONUTF8 = "1"' in ps1_text
    for agent_dir in (".claude", ".gemini", ".codex", ".cursor"):
        assert agent_dir in ps1_text

    if sys.platform == "win32":
        # Verify Windows PowerShell 5.1 parses install.ps1 with zero syntax errors
        parse_cmd = (
            "$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1_path}', [ref]$null, [ref]$errors); "
            "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.Message }; exit 1 }"
        )
        ps_proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", parse_cmd],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert ps_proc.returncode == 0, f"PowerShell 5.1 syntax errors: {ps_proc.stderr}"

    sh_bytes = sh_path.read_bytes()
    assert b"\r\n" not in sh_bytes, "install.sh must use LF-only line endings"
    sh_text = sh_bytes.decode("utf-8")
    assert sh_text.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in sh_text
    assert "export PYTHONUTF8=1" in sh_text
    assert "ln -sfn" in sh_text
    for agent_dir in (".claude", ".gemini", ".codex", ".cursor"):
        assert agent_dir in sh_text

    pyproject_text = pyproject_path.read_text(encoding="utf-8")
    assert 'name = "agentview"' in pyproject_text
    assert 'agentview = "scripts.run_audit:main"' in pyproject_text
    assert 'agentview-mcp = "scripts.mcp_server:main"' in pyproject_text
    deps_section = pyproject_text.split("[project.optional-dependencies]")[0]
    assert "easyocr" not in deps_section
    assert "torch" not in deps_section
    assert "easyocr" in pyproject_text.split("[project.optional-dependencies]")[1]
