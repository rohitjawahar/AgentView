# AgentView Scoring & Standards Rubric

This reference mirrors the exact scoring weights, detection thresholds, and security guardrails implemented in AgentView (`backend/app/services/scorer.py`, `vision_audit.py`, `standards.py`, `crawler.py`, and `security.py`).

## Overall Score Formula

```text
overall_score = round(0.5 * visual_score + 0.5 * comprehension_score)   # clamped 0..100
```

- **Visual Legibility**: `50%` weight (`0–100`)
- **Comprehension / Standards**: `50%` weight (`0–100`)
- **WAF / Bot-Block Override**: If the target returns an HTTP block status (`403`, `429`, `503`) or matches a WAF/challenge page signature (`access denied`, `you don't have permission`, `just a moment...`, `attention required`, `errors.edgesuite.net`, `verify you are human`), AgentView emits a single `P0` `agent_blocked` issue and forces:
  - `visual_score = 0`
  - `comprehension_score = 0`
  - `overall_score = 0`

---

## 1. Visual Legibility Score (50% Weight)

Starts at `100` and deducts a fixed penalty per detected visual issue, clamped to `0–100` (**no per-category penalty caps** in `backend/app/services/vision_audit.py`):

```text
visual_score = max(0, min(100, 100 - sum(SEVERITY_PENALTIES[i.severity] for i in issues)))
```

| Severity | Penalty | Annotation Color | Typical Meaning |
| :---: | :---: | :--- | :--- |
| **P0** | `-22` pts | Red | Critical agent blocker (WAF block or occluded primary CTA) |
| **P1** | `-9` pts | Amber | High-impact legibility or clickability failure |
| **P2** | `-4` pts | Blue | Moderate ergonomic or visual-labeling gap |

### DOM Scan Window & Inclusion/Exclusion Rules (`crawler.py`)

- **Viewport & Height Cap**: `desktop` = `1440×900`, `mobile` = `390×844`; bounding boxes are clamped to `x ∈ [0, vw]` and `y ∈ [0, min(scrollHeight, 3600)]` (`MAX_FULL_PAGE_HEIGHT = 3600`). Elements completely outside `[0..vw, 0..3600]` (e.g., footers below `3600px`) are excluded.
- **Interactive Selector**: `button, a[href], input:not([type="hidden"]), select, textarea, [role="button"], [role="link"], [onclick]`.
- **Visibility Exclusion**: Ancestor walk skips any element where self or an ancestor has `display: none`, `visibility: hidden | collapse`, or `opacity <= 0.05`, or whose clamped bounding box has `w <= 0` or `h <= 0`.
- **Element-Type Mapping**:
  - `link`: `<a>` or `[role="link"]`.
  - `input`: `<select>`, `<textarea>`, or `<input>` whose `type` is not `button`, `submit`, or `reset`.
  - `button`: All other matched elements (`<button>`, `[role="button"]`, `[onclick]`, `<input type="button|submit|reset">`).
- **Inline / Nav / Footer Links**: `crawler.py` does **not** filter out inline prose or `<nav>`/`<footer>` `a[href]` links if they are visible and fall within `y <= 3600px`.

### Visual Checks & Exact Thresholds

1. **Bot / WAF Block (`agent_blocked`) — P0 (forces score to `0`)**
   - Triggered by HTTP `403`, `429`, or `503`, or known challenge/denial text in `<title>` / body.
   - Vision agents cannot render or interact with the page at all.
2. **Visual Occlusion (`visual_occlusion`) — P0 (`-22` pts)**
   - Targets: Primary CTAs (`is_primary_cta` — `button`, `input[type="submit"]`, or matching CTA text/class) and `button` elements.
   - Triggered when a visible non-containing overlay (`position: fixed|sticky`, `role="dialog"|"alertdialog"`, `aria-modal="true"`, or `position: absolute` with modal/cookie/banner id/class and `z-index >= 10`, sized `>= 80×36px`, excluding non-dialog transparent wrappers covering `>= 95%` of viewport) with `overlay.z_index >= target.z_index` covers **> 20%** (`> 0.20`) of the target's bounding box area.
3. **Tiny Click Targets (`tiny_click_target`) — P1 (`-9` pts) or P2 (`-4` pts)**
   - Targets: All visible interactive elements (`button`, `link`, `input`) inside `y <= 3600px` (no inter-target crowding check and no inline-link exclusion).
   - Triggered when `width < 32px` OR `height < 32px`.
   - **P1** if `width < 24px` OR `height < 24px` OR `element_type` is `button` or `input`.
   - **P2** if `element_type` is `link` with both dimensions `>= 24px` and at least one `< 32px`.
4. **Low Contrast (`low_contrast`) — P1 (`-9` pts) or P2 (`-4` pts)**
   - Estimated WCAG 2.1 contrast ratio computed via Otsu luminance split (80th-percentile light vs 20th-percentile dark relative luminance, inset by up to `2px` when `w >= 12` and `h >= 12`) on cropped boxes `>= 8×8px`.
   - Threshold: **`< 4.5:1`**.
   - Interactive elements (with non-empty DOM text or overlapping OCR text) below `4.5:1`: **P1**.
   - Standalone OCR text regions (`--vision` / API EasyOCR) not already overlapping a checked interactive box (`IoU >= 0.30` or box overlap): **P1** if `< 3.0:1`, **P2** if `3.0:1 <= ratio < 4.5:1`.
5. **Unlabeled Icon Buttons (`unlabeled_icon_button`) — P1 (`-9` pts) or P2 (`-4` pts)**
   - Targets: `button` elements ONLY (never `link` or `input`) sized `>= 12×12px` with zero overlapping visible OCR text (cross-checked against OpenCV Canny UI contours, IoU `>= 0.15`).
   - **P1** if missing both visible text and DOM `aria-label` / `title`.
   - **P2** if DOM `aria-label` / `title` exists (accessible to DOM/screen-reader agents, but visually unlabeled for pixel-only vision agents).
   - *Mode note*: In `--fast` CLI mode (`scripts/run_audit.py`), EasyOCR is skipped and visible interactive DOM element text boxes are passed as `ocr_regions` (so buttons with visible DOM text are treated as labeled, while standalone non-interactive body text is not contrast-checked). Pass `--vision` to enable EasyOCR text-region detection.

---

## 2. Comprehension / Standards Score (50% Weight)

Computed across **four 25-point pillars** (`0–100` total):

### Pillar 1: `/llms.txt` Standard (`0–25` pts)

Evaluates `<origin>/llms.txt` (must return HTTP `200` with non-empty content):

| Criterion | Points | Exact Check |
| :--- | :---: | :--- |
| File exists (HTTP 200) | `+10` | `llms_txt_exists == True` |
| H1 title line | `+5` | Line matching `^#\s+\S+` |
| Blockquote summary | `+5` | Line matching `^>\s+\S+` |
| H2 link section(s) | `+5` | At least one `^##\s+\S+` heading followed by a Markdown link bullet (`- [Title](url)` or `* [Title](url)`) |

If `/llms.txt` is missing, this pillar scores `0`.

### Pillar 2: Structured Data — JSON-LD & Open Graph (`0–25` pts)

Evaluates `<script type="application/ld+json">` blocks (including `@graph` and nested `offers`/`mainEntity`/`itemOffered`/`publisher`/`manufacturer` nodes) and Open Graph `<meta>` tags:

| Criterion | Points | Exact Check |
| :--- | :---: | :--- |
| Valid JSON-LD present | `+5` | `raw_blocks_count > invalid_blocks_count` |
| Product or App schema | `+10` | `@type` includes `Product` or `SoftwareApplication` |
| Offer schema | `+5` | `@type` includes `Offer` or `AggregateOffer` |
| Organization or Open Graph fallback | `+5` | `@type` includes `Organization` **OR** both `og:title` and `og:description` are present |

### Pillar 3: Semantic Headings & `robots.txt` AI Bot Policy (`0–25` pts)

| Criterion | Points | Exact Check |
| :--- | :---: | :--- |
| `<h1>` structure | `+10` / `+5` / `0` | Single `<h1>` (`+10`); multiple `<h1>`s (`+5`); zero `<h1>` (`0`) |
| `<h2>` structure & order | `+7` (+`3`) | At least one `<h2>` (`+7`), plus `+3` if the first `<h1>` precedes the first `<h2>` (`10` pts max) |
| `robots.txt` AI crawler access | `0–5` | `round(5 * allowed_agents / 8)` for root `/` access via `RobotFileParser`. Missing/empty `robots.txt` defaults to all allowed (`+5`). |

Checked AI user-agents (8): `GPTBot`, `OAI-SearchBot`, `ChatGPT-User`, `ClaudeBot`, `anthropic-ai`, `PerplexityBot`, `Google-Extended`, `CCBot`.

### Pillar 4: Extractable Product & Pricing Facts (`0–25` pts)

Evaluates deterministic extraction from JSON-LD, Open Graph/meta tags, and `<main>` -> `<article>` -> `<body>` (after stripping `<script>`, `<style>`, `<noscript>`, `<svg>`, `<template>` and excluding elements inside `<nav>`, `<header>`, `<footer>`):

| Criterion | Points | Exact Check |
| :--- | :---: | :--- |
| Product / page name | `+4` | Resolved from JSON-LD `name` -> first `<h1>` -> `og:title` -> `<title>` |
| Description | `+4` | Resolved from JSON-LD `description` -> `og:description` -> `<meta name="description">` -> first main `<p>` (25–500 chars) |
| Pricing signal | `+9` | JSON-LD `Offer.price` / `lowPrice` **OR** visible price match (`$`, `€`, `£`, `USD`, `EUR`, `GBP`) inside a leaf `p`/`li`/`td`/`dd`/`div` block whose enclosing `<section>`/`<article>` `<h2>`/`<h3>` OR `±80`-char window matches pricing context keywords (`/mo`, `/month`, `/yr`, `/year`, `/user`, `/seat`, `/wk`, `/week`, `plan`, `plans`, `tier`, `tiers`, `pricing`, `price`, `priced`, `per month\|year\|user\|seat\|unit\|transaction`, `billed monthly\|annually\|yearly`, `free`, `enterprise`, `fee`, `fees`, `starting at`, `subscription`, `pro`, `starter`) |
| Feature bullets | `+8` / `+4` / `0` | Main-content `<li>` items (`8–220` chars, not a single link covering the whole `<li>`, and either `>= 3` words or inside a section whose `<h2>`/`<h3>` matches `feature\|benefit\|capabilit\|why\|what you get\|included\|spec\|highlight\|how it works\|plan`): `>= 2` features (`+8`), `1` feature (`+4`), `0` (`0`) |

---

## 3. Security Guardrails Built Into AgentView

- **SSRF & Redirect Protection**: Allows only `http://` and `https://`. Blocks loopback (`127.0.0.0/8`, `::1`, `localhost`) unless `--allow-localhost` (or `AGENTVIEW_ALLOW_LOCALHOST=true`) is explicitly set. Always blocks RFC 1918 private networks, link-local / cloud metadata (`169.254.0.0/16`, `fe80::/10`), CGNAT (`100.64.0.0/10`), multicast, unspecified, reserved, IPv4-mapped IPv6, and obfuscated decimal/hex/octal IP literals across initial URLs, sub-requests, up to `5` redirects, and `/robots.txt` + `/llms.txt` fetches.
- **Resource Limits**: `30s` crawl timeout, `5 MB` HTML cap, `3600px` max full-page screenshot height.
- **Output Path Safety**: Rejects `..` path traversal, null bytes, filesystem roots, and OS system directories.
- **Prompt-Injection Hygiene**: Strips HTML comments, BiDi/zero-width Unicode, control characters, fake prompt tags (`<system>`, `<instructions>`, `<tool_call>`, etc.), and delimiter breakouts; frames `page-mirror.md` with per-run random nonce tags (`<<<UNTRUSTED_PAGE_CONTENT_*>>>`).

---

## 4. Remediation Quick Reference

| Finding / Gap | Concrete Fix |
| :--- | :--- |
| `agent_blocked` (P0) | Allow verified AI/browser user-agents on public marketing/docs routes or serve static pre-rendered HTML / `/llms.txt` without JS challenge walls. |
| `visual_occlusion` (P0) | Reserve layout space for sticky headers/banners, make cookie/promo modals non-blocking or easily dismissible, and ensure fixed overlays do not cover hero CTAs (>20% overlap). |
| `tiny_click_target` (P1/P2) | Set `min-width: 32px; min-height: 32px;` (ideally `44x44px` on mobile) via padding or hit-area expansion on buttons, inputs, and links. |
| `low_contrast` (P1/P2) | Increase foreground/background contrast to at least `4.5:1` (WCAG AA normal text) on buttons, links, inputs, and body text; avoid pale text over translucent overlays or busy imagery. |
| `unlabeled_icon_button` (P1/P2) | Add both `aria-label` for DOM accessibility **and** a short visible text label (or clear visual label next to icons) so pixel-only vision agents can identify the action. |
| Missing `/llms.txt` (up to 25 pts) | Publish `/llms.txt` at the site origin with a `# Title`, `> Summary` blockquote, and `## Section` lists of `- [Link Title](https://...)` bullets (starting from `--out-dir/llms.txt`). |
| Missing JSON-LD / OG (up to 25 pts) | Embed a valid `<script type="application/ld+json">` `Product` or `SoftwareApplication` block with `offers` (`Offer`/`AggregateOffer`) and `Organization`, plus `og:title` and `og:description` (starting from `--out-dir/product-schema.json`). |
| Heading / `robots.txt` gaps (up to 25 pts) | Keep exactly one `<h1>` above `<h2>` section headings; verify `robots.txt` permits desired AI search/assistant user-agents (`GPTBot`, `ClaudeBot`, `PerplexityBot`, `OAI-SearchBot`, etc.). |
| Missing product/pricing facts (up to 25 pts) | Render product name, concise description, clear currency pricing with context (e.g., `$29/mo`), and structured `<ul><li>` feature bullets in visible `<main>` HTML (not hidden solely in canvas/images). |
