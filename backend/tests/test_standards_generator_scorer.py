"""Unit tests for standards.py, generator.py, and scorer.py."""

from __future__ import annotations

import json

from app.services.generator import MISSING_FIELD_PLACEHOLDER, generate_agent_artifacts
from app.services.scorer import compute_comprehension_score, compute_overall_score, score_audit
from app.services.standards import (
    analyze_robots_txt_for_ai,
    analyze_standards,
    validate_llms_txt,
)

RICH_PRODUCT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Acme Sensor Pro | Acme Hardware</title>
  <meta name="description" content="Industrial temperature sensor with 5-year battery life." />
  <meta property="og:title" content="Acme Sensor Pro" />
  <meta property="og:description" content="Industrial temperature sensor with 5-year battery life." />
  <meta property="og:site_name" content="Acme Hardware" />
  <meta property="og:image" content="https://acme.example.com/images/sensor.png" />
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Organization",
        "name": "Acme Hardware",
        "url": "https://acme.example.com"
      },
      {
        "@type": "Product",
        "name": "Acme Sensor Pro",
        "description": "Industrial temperature sensor with 5-year battery life.",
        "sku": "ACME-S100",
        "brand": {"@type": "Brand", "name": "Acme Hardware"},
        "image": "https://acme.example.com/images/sensor.png",
        "offers": {
          "@type": "Offer",
          "price": "149.00",
          "priceCurrency": "USD",
          "availability": "https://schema.org/InStock"
        }
      }
    ]
  }
  </script>
  <script type="application/ld+json">{ invalid json here </script>
</head>
<body>
  <main>
    <h1>Acme Sensor Pro</h1>
    <p>Monitor warehouse cold-chain temperatures with sub-degree accuracy and zero wiring.</p>
    <section>
      <h2>Key Features</h2>
      <ul>
        <li>Five-year replaceable lithium battery life in sub-zero environments</li>
        <li>Instant MQTT and webhook alerts when thresholds are breached</li>
        <li>IP67 waterproof aluminum enclosure rated to -40C</li>
      </ul>
    </section>
    <section>
      <h2>Pricing</h2>
      <p>Starting at $149.00 per unit with volume discounts available.</p>
      <a href="/docs/sensor-pro">API Documentation</a>
      <a href="/pricing">Compare Plans</a>
    </section>
  </main>
</body>
</html>
"""

VALID_LLMS_TXT = """# Acme Hardware

> Industrial IoT sensors and cold-chain telemetry hardware.

## Documentation

- [API Documentation](https://acme.example.com/docs/sensor-pro)
- [Quickstart Guide](https://acme.example.com/docs/quickstart)
"""

SPARSE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><title>Mystery Page</title></head>
<body>
  <div>Welcome to our site.</div>
</body>
</html>
"""


def test_standards_parses_rich_html_json_ld_og_headings_and_facts() -> None:
    robots_txt = """
    User-agent: GPTBot
    Disallow: /

    User-agent: ClaudeBot
    Disallow: /

    User-agent: *
    Allow: /
    """
    result = analyze_standards(
        html=RICH_PRODUCT_HTML,
        url="https://acme.example.com/products/sensor-pro",
        llms_txt_exists=True,
        llms_txt_content=VALID_LLMS_TXT,
        robots_txt_exists=True,
        robots_txt_status=200,
        robots_txt_content=robots_txt,
    )

    assert result.json_ld.raw_blocks_count == 2
    assert result.json_ld.invalid_blocks_count == 1
    assert result.json_ld.has_product is True
    assert result.json_ld.has_organization is True
    assert result.json_ld.has_offer is True

    assert result.open_graph.og_title == "Acme Sensor Pro"
    assert result.open_graph.og_site_name == "Acme Hardware"

    assert result.headings.has_single_h1 is True
    assert result.headings.has_h2_sections is True
    assert result.headings.h1_precedes_h2 is True
    assert result.headings.h2_texts == ["Key Features", "Pricing"]

    assert result.facts.product_name == "Acme Sensor Pro"
    assert result.facts.price == "149.00"
    assert result.facts.price_currency == "USD"
    assert len(result.facts.feature_signals) == 3
    assert any("$149.00" in p or "149.00" in p for p in result.facts.pricing_signals)

    assert result.llms_txt.is_valid is True
    assert result.llms_txt.has_h1_title is True
    assert result.llms_txt.has_blockquote_summary is True
    assert result.llms_txt.has_h2_link_sections is True

    assert result.robots_ai.agent_rules["GPTBot"] == "disallowed"
    assert result.robots_ai.agent_rules["ClaudeBot"] == "disallowed"
    assert result.robots_ai.agent_rules["PerplexityBot"] == "allowed"


def test_llms_txt_validation_detects_missing_sections() -> None:
    incomplete = "# Title Only\n\nJust plain text without blockquote or H2 link sections.\n"
    check = validate_llms_txt(exists=True, content=incomplete)
    assert check.exists is True
    assert check.has_h1_title is True
    assert check.has_blockquote_summary is False
    assert check.has_h2_link_sections is False
    assert check.is_valid is False


def test_robots_txt_wildcard_disallow_and_specific_allow() -> None:
    robots = """
    User-agent: *
    Disallow: /

    User-agent: OAI-SearchBot
    Allow: /
    """
    check = analyze_robots_txt_for_ai(exists=True, status_code=200, content=robots)
    assert check.agent_rules["OAI-SearchBot"] == "allowed"
    assert check.agent_rules["GPTBot"] == "disallowed"
    assert check.agent_rules["ClaudeBot"] == "disallowed"


def test_generator_never_hallucinates_missing_fields() -> None:
    standards = analyze_standards(
        html=SPARSE_HTML,
        url="https://mystery.example.com/",
        llms_txt_exists=False,
        robots_txt_exists=False,
    )
    artifacts = generate_agent_artifacts(standards)

    # Generated /llms.txt must still be spec-compliant per llmstxt.org
    llms_check = validate_llms_txt(exists=True, content=artifacts.llms_txt)
    assert llms_check.is_valid is True
    assert MISSING_FIELD_PLACEHOLDER in artifacts.llms_txt

    # Markdown mirror marks missing pricing, value prop, and features explicitly
    assert "## Value Proposition" in artifacts.markdown_mirror
    assert "## Key Features" in artifacts.markdown_mirror
    assert "## Pricing" in artifacts.markdown_mirror
    assert artifacts.markdown_mirror.count(MISSING_FIELD_PLACEHOLDER) >= 3

    # JSON-LD must be valid JSON and mark missing fields with placeholder
    parsed_ld = json.loads(artifacts.json_ld_product)
    assert parsed_ld["@context"] == "https://schema.org"
    assert parsed_ld["@type"] in {"Product", "SoftwareApplication"}
    assert parsed_ld["offers"]["price"] == MISSING_FIELD_PLACEHOLDER
    assert parsed_ld["offers"]["priceCurrency"] == MISSING_FIELD_PLACEHOLDER
    assert parsed_ld["description"] == MISSING_FIELD_PLACEHOLDER


def test_generator_emits_extracted_facts_accurately() -> None:
    standards = analyze_standards(
        html=RICH_PRODUCT_HTML,
        url="https://acme.example.com/products/sensor-pro",
        llms_txt_exists=True,
        llms_txt_content=VALID_LLMS_TXT,
    )
    artifacts = generate_agent_artifacts(standards)

    assert validate_llms_txt(True, artifacts.llms_txt).is_valid is True
    assert "Acme Sensor Pro" in artifacts.llms_txt
    assert "https://acme.example.com/docs/sensor-pro" in artifacts.llms_txt

    assert "Five-year replaceable lithium battery life" in artifacts.markdown_mirror
    assert "149.00" in artifacts.markdown_mirror

    parsed_ld = json.loads(artifacts.json_ld_product)
    assert parsed_ld["@type"] == "Product"
    assert parsed_ld["name"] == "Acme Sensor Pro"
    assert parsed_ld["sku"] == "ACME-S100"
    assert parsed_ld["offers"]["price"] == "149.00"
    assert parsed_ld["offers"]["priceCurrency"] == "USD"


def test_scorer_50_50_weighting_and_comprehension_bounds() -> None:
    rich_standards = analyze_standards(
        html=RICH_PRODUCT_HTML,
        url="https://acme.example.com/products/sensor-pro",
        llms_txt_exists=True,
        llms_txt_content=VALID_LLMS_TXT,
        robots_txt_exists=True,
        robots_txt_status=200,
        robots_txt_content="User-agent: *\nAllow: /\n",
    )
    rich_breakdown = compute_comprehension_score(rich_standards)
    assert rich_breakdown.total == 100

    sparse_standards = analyze_standards(
        html=SPARSE_HTML,
        url="https://mystery.example.com/",
        llms_txt_exists=False,
        robots_txt_exists=False,
    )
    sparse_breakdown = compute_comprehension_score(sparse_standards)
    assert sparse_breakdown.total < 25

    assert compute_overall_score(80, 60) == 70
    assert compute_overall_score(100, 0) == 50

    summary = score_audit(visual_score=80, standards=rich_standards)
    assert summary.visual_score == 80
    assert summary.comprehension_score == 100
    assert summary.overall_score == 90


def test_pricing_extraction_ignores_demo_widgets_and_keeps_contextual_pricing() -> None:
    html = """<!DOCTYPE html>
    <html>
    <body>
      <main>
        <h1>PayStack Demo</h1>
        <section>
          <h2>Interactive Checkout Preview</h2>
          <p>Sample order: Pay $120.00 to Acme Coffee Roasters. FX convert €500.00 to $542.10 instantly.</p>
          <p>Recent payout settled: $4,820.50 to checking account.</p>
        </section>
        <section>
          <h2>Transparent Pricing</h2>
          <p>Starter plan is $29/mo with a 2.9% + $0.30 transaction fee. Enterprise tiers available.</p>
        </section>
      </main>
    </body>
    </html>
    """
    result = analyze_standards(html=html, url="https://paystack.example.com/")
    signals = result.facts.pricing_signals

    assert "$29/mo" in signals
    assert "$0.30" in signals
    assert "$120.00" not in signals
    assert "€500.00" not in signals
    assert "$542.10" not in signals
    assert "$4,820.50" not in signals
