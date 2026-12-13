# AgentView — Product Requirements Document (PRD)

> **One-line summary:** AgentView audits any public web page through the eyes of vision-based AI agents and LLM crawlers, scoring visual legibility and structured fact extraction while generating ready-to-ship `/llms.txt`, Markdown mirror, and JSON-LD `Product` artifacts.

---

## 1. Problem Statement

Consumer discovery and commerce are rapidly shifting from human browser sessions to **vision-based AI agents** (computer-use agents operating headless browsers) and **LLM retrieval pipelines**. Today, most production websites silently fail both:

1. **Vision-Agent Breakages:** Cookie banners, intrusive modals, low-contrast CTAs, overlapping sticky headers, tiny tap targets, and canvas/image-embedded text cause computer-use agents to misread prices, miss primary actions, or get stuck in navigation loops across desktop and mobile viewports.
2. **Missing Machine-Readable Context:** Pages frequently lack a `/llms.txt` index, clean semantic Markdown mirrors, or complete `schema.org/Product` JSON-LD markup. Without structured product facts (name, price, availability, SKU, specs), LLMs hallucinate attributes or drop the brand from agentic recommendations.

Teams currently have no unified diagnostic tool to measure how "agent-ready" their site is—or to generate the missing structured artifacts in one workflow.

---

## 2. Target Persona

**Primary Persona: Growth & Platform Product Managers**
- **Role:** PMs owning organic acquisition, storefront/landing-page conversion, SEO/GEO (Generative Engine Optimization), or core web platform standards at e-commerce, SaaS, and marketplace companies.
- **Pain Points:** Cannot quantify why AI shopping/research assistants misquote pricing, fail to complete flows, or omit their products; struggle to translate vague "AI readiness" initiatives into prioritized engineering tickets.
- **Jobs to Be Done:**
  - Run a fast, repeatable desktop and mobile audit on any public URL.
  - See an annotated visual overlay of P0/P1/P2 blockers (what breaks an agent's vision/OCR) to prioritize fixes with engineering and design.
  - Export copy-pasteable `/llms.txt`, Markdown mirror, and `Product` JSON-LD artifacts to close comprehension gaps immediately.

---

## 3. Success Metrics

### Core Product Scores (Reported Per Audit)
| Metric | Range | Definition |
| :--- | :---: | :--- |
| **Agent Visual Legibility Score** (`visual_score`) | `0–100` | Measures how reliably a vision-based AI agent can render, read (via OCR & contrast/layout analysis), and target key page elements without viewport obstruction or P0/P1 visual blockers. |
| **Product Fact Extraction Score** (`comprehension_score`) | `0–100` | Measures the completeness, validity, and ambiguity-free extractability of core product and page facts from DOM structure, `/llms.txt`, and `schema.org/Product` JSON-LD. |
| **Overall Agent-Readiness Score** (`overall_score`) | `0–100` | Weighted composite of Visual Legibility and Product Fact Extraction, giving Growth & Platform PMs a single benchmark KPI to track over time. |

### Adoption & Outcome KPIs (V1 Launch)
- **Diagnostic Clarity:** ≥ 80% of audited URLs return an annotated screenshot, prioritized `P0`/`P1`/`P2` issue list, and valid generated artifacts within 30 seconds.
- **Artifact Utilization:** ≥ 50% of PM audit sessions result in copying or downloading at least one generated artifact (`/llms.txt`, Markdown mirror, or JSON-LD).
- **Score Improvement:** Returning teams improve their audited page's `overall_score` by ≥ 20 points after resolving P0 visual issues and shipping generated artifacts.

---

## 4. Non-Goals (Out of Scope for V1)

- **Autonomous Multi-Step Transactions:** AgentView diagnoses single-page legibility and comprehension; it does **not** execute logins, add-to-cart flows, or real checkouts.
- **Authenticated / Paywalled Crawling:** V1 targets publicly accessible URLs only (no credential vaults, SSO replay, or CAPTCHA solving).
- **Automated CMS Publishing / PR Creation:** AgentView generates ready-to-deploy artifacts for human review; it does not directly commit code or push to Shopify/CMS APIs in V1.
- **Traditional SEO or Legal Accessibility Auditing:** AgentView is not a replacement for Lighthouse, Screaming Frog, or formal WCAG/ADA compliance certification suites.
- **Continuous Site-Wide Scheduling:** V1 focuses on on-demand single-URL audits rather than full-domain scheduled crawling and alerting.

---

## 5. Project Architecture

```text
AgentView/
├── backend/                 # Python 3.11+ FastAPI service (Playwright, OpenCV, EasyOCR, BS4/lxml)
│   ├── app/
│   │   ├── main.py          # FastAPI entrypoint & /api/health
│   │   └── schemas.py       # Pydantic request/response contracts
│   ├── tests/               # Pytest suite
│   ├── pyproject.toml
│   └── requirements.txt
├── frontend/                # Next.js App Router (TypeScript + Tailwind CSS)
│   ├── src/
│   │   ├── app/             # App Router pages & layouts
│   │   └── types/           # TypeScript API contracts
│   └── package.json
├── .gitignore
└── README.md
```

---

## 6. Setup Instructions

### Prerequisites
- **Python 3.11+** (recommended: 3.11 or 3.12 for prebuilt EasyOCR/PyTorch wheels; 3.11+ supported)
- **Node.js 20+** and **npm** (for the Next.js frontend)

### Backend Setup (`backend/`)

```bash
cd backend

# 1. Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Install Playwright Chromium browser binaries
playwright install chromium

# 4. Run the FastAPI development server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Verify the backend is healthy:
```bash
curl http://localhost:8000/api/health
# {"status":"ok","service":"agentview-api","version":"0.1.0"}
```

Run backend tests:
```bash
pytest
```

### Frontend Setup (`frontend/`)

```bash
cd frontend

# 1. Configure environment variables (optional; defaults to http://localhost:8000)
cp .env.example .env.local

# 2. Install Node dependencies
npm install

# 3. Start the Next.js development server
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser.
