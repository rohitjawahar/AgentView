<p align="center">
  <img src="assets/agentview-logo.svg" alt="AgentView Logo" width="320" />
</p>

<h1 align="center">AgentView</h1>

<p align="center">
  <strong>Audit public URLs and localhost web UIs for AI vision-agent legibility and LLM comprehension — locally via CLI, MCP, AI Agent Skill, or Web Dashboard.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=next.js&logoColor=white" alt="Next.js 15" />
  <img src="https://img.shields.io/badge/MCP-Server-6B46C1?style=flat-square" alt="MCP Server" />
  <img src="https://img.shields.io/badge/Security-Read--Only%20%26%20SSRF--Hardened-16A34A?style=flat-square" alt="Read-Only & SSRF-Hardened" />
</p>

---

## Visual Preview

AgentView renders pages in headless Chromium, scores visual legibility and structured LLM comprehension, overlays **P0 (Red)**, **P1 (Amber)**, and **P2 (Blue)** diagnostic boxes, and generates ready-to-ship `/llms.txt`, Markdown mirror, and JSON-LD artifacts.

<table>
  <thead>
    <tr>
      <th width="50%">Human View — <code>original.png</code></th>
      <th width="50%">Agent Vision — <code>annotated.png</code> (P0 / P1 / P2 Bounding Boxes)</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><img src="assets/preview-original.png" alt="Human View — original.png" /></td>
      <td><img src="assets/preview-annotated.png" alt="Agent Vision — annotated.png with P0/P1/P2 Bounding Boxes" /></td>
    </tr>
  </tbody>
</table>

<details>
<summary><strong>Sample CLI Output (JSON)</strong> — <code>agentview audit https://acme-cloud.example.com/pricing</code></summary>

```json
{
  "url": "https://acme-cloud.example.com/pricing",
  "final_url": "https://acme-cloud.example.com/pricing",
  "title": "Acme Cloud — AI Workflow Telemetry | Pricing",
  "viewport": "desktop",
  "mode": "fast",
  "blocked": false,
  "blocked_reason": null,
  "scores": {
    "overall": 61,
    "visual": 47,
    "comprehension": 75
  },
  "issue_counts": {
    "P0": 1,
    "P1": 4,
    "P2": 1,
    "total": 6
  },
  "top_issues": [
    {
      "severity": "P0",
      "category": "visual_occlusion",
      "description": "Sticky/modal overlay blocks 52% of primary CTA 'Start Free Trial' (IoU=0.10), preventing reliable clicks."
    },
    {
      "severity": "P1",
      "category": "json_ld_mismatch",
      "description": "JSON-LD Offer.price mismatch: visible page shows '$49/mo' vs. JSON-LD 'USD 29'. Update JSON-LD Offer.price to match the…"
    },
    {
      "severity": "P1",
      "category": "low_contrast",
      "description": "Low contrast (2.45:1 < 4.5:1 WCAG) on button 'Compare Enterprise Plans'."
    },
    {
      "severity": "P1",
      "category": "tiny_click_target",
      "description": "Interactive button '?' is 20x20px (minimum 32x32px recommended)."
    },
    {
      "severity": "P1",
      "category": "unlabeled_icon_button",
      "description": "Icon-only button has zero visible OCR text and no aria-label."
    }
  ],
  "out_dir": "./.agentview-out",
  "files": [
    "original.png",
    "annotated.png",
    "report.json",
    "llms.txt",
    "page-mirror.md",
    "product-schema.json"
  ]
}
```

</details>

---

## What AgentView Audits & Generates

- **Visual Legibility (`50%` weight):**
  - **WCAG 2.1 Contrast (`< 4.5:1`)** across interactive controls and optional EasyOCR text regions (`--vision`).
  - **Tiny Click Targets (`< 32px`)** on buttons, links, and inputs across desktop (`1440×900`) and mobile (`390×844`) viewports.
  - **Overlay Occlusion (`> 20%`)** when cookie banners, sticky bars, or modals block primary CTAs.
  - **Unlabeled Controls** flagging icon-only buttons, inputs, and role-based controls missing visible text or `aria-label`.
  - **WAF / Bot-Block Detection** forcing a `0/0/0` score on HTTP `403`/`429`/`503` responses or bot-challenge interstitials.
- **LLM Comprehension (`50%` weight):**
  - **`/llms.txt` Standard** validation (`H1` title, blockquote summary, `H2` link sections).
  - **Structured Data** checks for `Product`/`SoftwareApplication` + `Offer`/`Organization` JSON-LD with Open Graph fallback.
  - **Semantic Headings & AI Crawler Access** scoring `H1`/`H2` hierarchy and `robots.txt` rules across 8 AI user-agents (`GPTBot`, `OAI-SearchBot`, `ChatGPT-User`, `ClaudeBot`, `anthropic-ai`, `PerplexityBot`, `Google-Extended`, `CCBot`).
  - **Fact Extraction & Cross-Validation** extracting product name, description, feature bullets, and pricing signals while flagging visible vs. JSON-LD price/name mismatches (`json_ld_mismatch`).
- **Ready-to-Ship Outputs:**
  - Spec-compliant **`llms.txt`**, nonce-framed **`page-mirror.md`**, XSS-escaped **`product-schema.json`**, full **`report.json`**, and **`original.png` / `annotated.png`** screenshots.
  - **1-Click "Copy Engineering Ticket"** Markdown export in the Web Dashboard with prioritized P0/P1/P2 fixes.
- **Layout Stability & Optional Accessibility (Informational):**
  - **Native CLS Tracking:** Captures Cumulative Layout Shift (`PerformanceObserver`) on every audit without altering the 50/50 Visual and Comprehension scores.
  - **Optional Offline `axe-core` Audit (`--a11y`):** Pass `--a11y` to `agentview audit <url>` to include bundled offline WCAG checks in `report.json` and CLI summaries with zero external CDN requests.

---

## Quick Start: Use as an AI Agent Skill (100% Local)

Run AgentView directly inside your AI coding agent or desktop chat with zero cloud dependencies (requires **Python 3.10+**).

### 1. Clone & Install

```bash
git clone https://github.com/rohitjawahar/AgentView.git && cd AgentView
```

- **Windows (PowerShell):** `.\install.ps1`
- **macOS / Linux:** `./install.sh`

The installer creates a local `.venv`, installs the `agentview` CLI and `agentview-mcp` server, ensures Playwright Chromium is ready, and links `SKILL.md` into your local agent skill directories.

### 2. Run from Any AI Agent

Open **Claude Code**, **Antigravity**, **Gemini CLI**, **Codex**, or **Cursor** and prompt:

> *"Audit https://example.com with AgentView"*

### 3. Use in Claude Desktop (MCP Server)

To call `audit_url` from normal Claude Desktop chat, add the local `agentview-mcp` entrypoint to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "agentview": { "command": "/path/to/AgentView/.venv/bin/agentview-mcp" }
  }
}
```

> **Windows:** set `"command"` to `"C:\\path\\to\\AgentView\\.venv\\Scripts\\agentview-mcp.exe"` (or `"C:\\path\\to\\AgentView\\.venv\\Scripts\\python.exe"` with `"args": ["C:\\path\\to\\AgentView\\scripts\\mcp_server.py"]`).

---

## Run Standalone Web Dashboard

### Prerequisites
- **Python 3.11+**
- **Node.js 20+** and **npm**
- *(Optional)* **Docker Desktop** / Docker Compose for containerized startup

### Run Locally (Two Terminals)

#### Terminal 1 — Backend API (`http://localhost:8000`)

```bash
cd backend

# 1. Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 2. Install Python dependencies & Playwright Chromium
pip install -r requirements.txt
playwright install chromium

# 3. Start the FastAPI server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Verify the backend health endpoint and run tests:
```bash
curl http://localhost:8000/api/health
# {"status":"ok","service":"agentview-api","version":"0.1.0"}

pytest -v
```

#### Terminal 2 — Frontend Dashboard (`http://localhost:3000`)

```bash
cd frontend

# 1. Configure API URL (optional; defaults to http://localhost:8000)
cp .env.example .env.local

# 2. Install dependencies & verify production build
npm install
npm run build

# 3. Start the Next.js development server
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser, enter any public URL, choose **Desktop** or **Mobile**, and click **Run Agent Audit**.

### Run with Docker Compose

```bash
docker compose up --build
```

Docker Compose binds both services strictly to loopback (`127.0.0.1`) ports:
- Frontend dashboard: [http://127.0.0.1:3000](http://127.0.0.1:3000) (`http://localhost:3000`)
- Backend API & OpenAPI docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) (`http://localhost:8000/docs`)

---

## Security & Privacy Guardrails

AgentView audits untrusted third-party web pages by design, so defense-in-depth guardrails are enforced across the CLI, MCP server, and FastAPI backend:

- **Read-Only by Default:** Audit flows never modify user code or site configuration without explicit user confirmation; CLI runs only write inside the validated `--out-dir` (rejecting `..` path traversal and system directories).
- **Untrusted Content Nonce Framing & Hidden-DOM Pruning:** Extracted page text and Markdown mirrors are isolated inside per-run random nonce delimiters (`<<<UNTRUSTED_PAGE_CONTENT_*>>>`) with hidden/invisible DOM text pruned to mitigate indirect prompt injection.
- **SSRF & Redirect Guard:** Playwright intercepts every navigation and subresource via `context.route` with `service_workers="block"`, auxiliary `/llms.txt` and `/robots.txt` fetches use a custom `HTTPRedirectHandler` with hop caps and private/loopback/cloud-metadata IP blocking, and localhost auditing in MCP requires the server-only `AGENTVIEW_ALLOW_LOCALHOST` environment variable rather than an LLM-supplied flag.
- **JSON-LD XSS Escaping:** Generated `product-schema.json` escapes `<`, `>`, and `&` as `\u003c`, `\u003e`, and `\u0026` so `<script type="application/ld+json">` snippets cannot break out of script context.

---

## Architecture, Docs & License

```text
AgentView/
├── LICENSE                       # MIT License
├── README.md                     # Quick start, visual preview & security overview
├── SKILL.md                      # Self-contained AI agent skill spec (3-mode priority)
├── pyproject.toml                # Local package config (`agentview` CLI & `agentview-mcp`)
├── install.ps1 / install.sh      # One-step local installer (.venv, Chromium, skill links)
├── docker-compose.yml            # Loopback-bound (127.0.0.1) full-stack container setup
├── docs/
│   └── PRD.md                    # Product Requirements Document (problem, persona, KPIs)
├── references/
│   └── standards_rubric.md       # Scoring rubric & artifact specifications
├── assets/
│   ├── agentview-logo.svg        # Static brand logo
│   ├── preview-original.png      # Sample audit: human view (original.png)
│   └── preview-annotated.png     # Sample audit: P0/P1/P2 annotated vision overlay
├── scripts/
│   ├── run_audit.py              # Headless CLI entrypoint (`agentview audit <url>`)
│   └── mcp_server.py             # FastMCP stdio server entrypoint (`agentview-mcp`)
├── backend/                      # Python 3.11+ FastAPI service (Playwright, OpenCV, EasyOCR, BS4)
│   ├── app/
│   │   ├── main.py               # FastAPI API (GET /api/health, POST /api/audit, SSE stream)
│   │   ├── schemas.py            # Pydantic request/response contracts
│   │   └── services/             # crawler.py, vision_audit.py, standards.py, generator.py, scorer.py, security.py
│   ├── tests/                    # Pytest unit, security guardrail, fixture, CLI/MCP & Playwright tests
│   ├── Dockerfile
│   └── requirements.txt
└── frontend/                     # Next.js 15 App Router (React 19, TypeScript, Astryx, Tailwind CSS)
    ├── src/
    │   ├── app/                  # App Router layout & AgentView dashboard page
    │   ├── components/           # AstryxThemeProvider & UI primitives
    │   ├── lib/utils.ts          # Shared frontend utilities
    │   └── types/                # TypeScript API contracts
    ├── Dockerfile
    └── package.json
```

### Documentation & License

- [Product Requirements Document (PRD)](docs/PRD.md) — Problem statement, target persona, success metrics, and V1 non-goals
- [Agent Skill Spec](SKILL.md) — Self-contained 3-mode AI agent skill instructions and CLI flag reference
- [Scoring & Standards Rubric](references/standards_rubric.md) — Detailed scoring rules, thresholds, and remediation examples
- [MIT License](LICENSE) — Open-source license
