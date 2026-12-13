"""Zero-hallucination generator for /llms.txt, Markdown mirror, and JSON-LD artifacts."""

from __future__ import annotations

import json
from collections import defaultdict

from app.schemas import AgentArtifacts
from app.services.standards import StandardsAuditResult

MISSING_FIELD_PLACEHOLDER = "[Missing on page - add manually]"
_SECTION_ORDER = ("Product & Pricing", "Documentation", "Key Pages", "Product & Overview")


def _or_missing(value: str | None) -> str:
    cleaned = (value or "").strip()
    return cleaned or MISSING_FIELD_PLACEHOLDER


def generate_llms_txt(standards: StandardsAuditResult) -> str:
    """Generate a spec-compliant /llms.txt document following llmstxt.org format."""
    facts = standards.facts
    lines = [
        f"# {_or_missing(facts.product_name or facts.site_name)}",
        "",
        f"> {_or_missing(facts.description)}",
        "",
        f"- Canonical URL: {facts.url}",
        f"- Pricing: {', '.join(facts.pricing_signals) if facts.pricing_signals else MISSING_FIELD_PLACEHOLDER}",
    ]
    if facts.brand:
        lines.append(f"- Organization / Brand: {facts.brand}")
    lines.append("")

    grouped: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for link in facts.key_links:
        grouped[link.section].append((link.title, link.url))
    if not grouped:
        grouped["Product & Overview"].append((facts.product_name or facts.site_name or "Audited Page", facts.url))

    ordered = [s for s in _SECTION_ORDER if s in grouped] + [s for s in grouped if s not in _SECTION_ORDER]
    for section in ordered:
        lines.extend([f"## {section}", ""])
        lines.extend(f"- [{title}]({url})" for title, url in grouped[section])
        lines.append("")

    if "Documentation" not in grouped:
        lines.extend(["## Optional", "", f"- Documentation & API Reference: {MISSING_FIELD_PLACEHOLDER}", ""])

    return "\n".join(lines).rstrip() + "\n"


def generate_markdown_mirror(standards: StandardsAuditResult) -> str:
    """Generate a clean, distraction-free Markdown mirror of extracted product facts."""
    facts = standards.facts
    lines = [
        f"# {_or_missing(facts.product_name or facts.site_name)}",
        "",
        f"Source: {facts.url}",
        "",
        "## Value Proposition",
        "",
    ]

    value_blocks = ([facts.description] if facts.description else []) + [
        p for p in facts.value_prop_paragraphs if p != facts.description
    ]
    for block in value_blocks or [MISSING_FIELD_PLACEHOLDER]:
        lines.extend([block, ""])

    lines.extend(["## Key Features", ""])
    lines.extend(f"- {item}" for item in (facts.feature_signals or [MISSING_FIELD_PLACEHOLDER]))
    lines.extend(["", "## Pricing", ""])
    lines.extend(f"- {item}" for item in (facts.pricing_signals or [MISSING_FIELD_PLACEHOLDER]))
    lines.append("")

    if standards.headings.h2_texts:
        lines.extend(["## Page Structure (H2 Outline)", ""])
        lines.extend(f"- {h2}" for h2 in standards.headings.h2_texts[:12])
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_json_ld_product(standards: StandardsAuditResult) -> str:
    """Generate a valid schema.org Product or SoftwareApplication JSON-LD snippet."""
    facts = standards.facts
    payload: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": facts.schema_type,
        "name": _or_missing(facts.product_name),
        "description": _or_missing(facts.description),
        "url": facts.url,
        "image": _or_missing(facts.image_url),
    }

    if facts.schema_type == "SoftwareApplication":
        payload["applicationCategory"] = _or_missing(facts.application_category)
        payload["operatingSystem"] = _or_missing(facts.operating_system)
        if facts.brand:
            payload["publisher"] = {"@type": "Organization", "name": facts.brand}
    else:
        payload["brand"] = {"@type": "Brand", "name": _or_missing(facts.brand)}
        payload["sku"] = _or_missing(facts.sku)

    payload["offers"] = {
        "@type": "Offer",
        "url": facts.url,
        "price": _or_missing(facts.price),
        "priceCurrency": _or_missing(facts.price_currency),
        "availability": _or_missing(facts.availability),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def generate_agent_artifacts(standards: StandardsAuditResult) -> AgentArtifacts:
    return AgentArtifacts(
        llms_txt=generate_llms_txt(standards),
        markdown_mirror=generate_markdown_mirror(standards),
        json_ld_product=generate_json_ld_product(standards),
    )
