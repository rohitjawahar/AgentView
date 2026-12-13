"""Zero-hallucination generator for /llms.txt, Markdown mirror, and JSON-LD artifacts."""

from __future__ import annotations

import json
from collections import defaultdict

from app.schemas import AgentArtifacts
from app.services.standards import ExtractedFacts, StandardsAuditResult

MISSING_FIELD_PLACEHOLDER = "[Missing on page - add manually]"


def _value_or_missing(value: str | None) -> str:
    cleaned = (value or "").strip()
    return cleaned if cleaned else MISSING_FIELD_PLACEHOLDER


def generate_llms_txt(standards: StandardsAuditResult) -> str:
    """Generate a spec-compliant /llms.txt document following llmstxt.org format.

    Only facts extracted from the audited page are emitted; missing fields are
    explicitly marked with MISSING_FIELD_PLACEHOLDER.
    """
    facts: ExtractedFacts = standards.facts
    title = _value_or_missing(facts.product_name or facts.site_name)
    summary = _value_or_missing(facts.description)

    lines: list[str] = [
        f"# {title}",
        "",
        f"> {summary}",
        "",
    ]

    # Concise factual context derived strictly from extracted page data
    pricing_line = (
        ", ".join(facts.pricing_signals)
        if facts.pricing_signals
        else MISSING_FIELD_PLACEHOLDER
    )
    lines.append(f"- Canonical URL: {facts.url}")
    lines.append(f"- Pricing: {pricing_line}")
    if facts.brand:
        lines.append(f"- Organization / Brand: {facts.brand}")
    lines.append("")

    # Group extracted links into H2 sections per llmstxt.org spec
    grouped: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for link in facts.key_links:
        grouped[link.section].append((link.title, link.url))

    # Ensure at least one valid H2 section with a markdown link exists
    if not grouped:
        primary_label = facts.product_name or facts.site_name or "Audited Page"
        grouped["Product & Overview"].append((primary_label, facts.url))

    section_order = ["Product & Pricing", "Documentation", "Key Pages", "Product & Overview"]
    ordered_sections = [s for s in section_order if s in grouped] + [
        s for s in grouped if s not in section_order
    ]

    for section in ordered_sections:
        lines.append(f"## {section}")
        lines.append("")
        for link_title, link_url in grouped[section]:
            lines.append(f"- [{link_title}]({link_url})")
        lines.append("")

    if "Documentation" not in grouped:
        lines.append("## Optional")
        lines.append("")
        lines.append(f"- Documentation & API Reference: {MISSING_FIELD_PLACEHOLDER}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_markdown_mirror(standards: StandardsAuditResult) -> str:
    """Generate a clean, distraction-free Markdown mirror of extracted product facts."""
    facts = standards.facts
    title = _value_or_missing(facts.product_name or facts.site_name)

    lines: list[str] = [
        f"# {title}",
        "",
        f"Source: {facts.url}",
        "",
        "## Value Proposition",
        "",
    ]

    if facts.description:
        lines.append(facts.description)
        lines.append("")

    extra_paragraphs = [
        p for p in facts.value_prop_paragraphs if p != facts.description
    ]
    if extra_paragraphs:
        for para in extra_paragraphs:
            lines.append(para)
            lines.append("")
    elif not facts.description:
        lines.append(MISSING_FIELD_PLACEHOLDER)
        lines.append("")

    lines.append("## Key Features")
    lines.append("")
    if facts.feature_signals:
        for feat in facts.feature_signals:
            lines.append(f"- {feat}")
    else:
        lines.append(f"- {MISSING_FIELD_PLACEHOLDER}")
    lines.append("")

    lines.append("## Pricing")
    lines.append("")
    if facts.pricing_signals:
        for price_item in facts.pricing_signals:
            lines.append(f"- {price_item}")
    else:
        lines.append(f"- {MISSING_FIELD_PLACEHOLDER}")
    lines.append("")

    if standards.headings.h2_texts:
        lines.append("## Page Structure (H2 Outline)")
        lines.append("")
        for h2 in standards.headings.h2_texts[:12]:
            lines.append(f"- {h2}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_json_ld_product(standards: StandardsAuditResult) -> str:
    """Generate a valid schema.org Product or SoftwareApplication JSON-LD snippet."""
    facts = standards.facts

    offer_block: dict[str, object] = {
        "@type": "Offer",
        "url": facts.url,
        "price": _value_or_missing(facts.price),
        "priceCurrency": _value_or_missing(facts.price_currency),
        "availability": _value_or_missing(facts.availability),
    }

    payload: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": facts.schema_type,
        "name": _value_or_missing(facts.product_name),
        "description": _value_or_missing(facts.description),
        "url": facts.url,
        "image": _value_or_missing(facts.image_url),
    }

    if facts.schema_type == "SoftwareApplication":
        payload["applicationCategory"] = _value_or_missing(facts.application_category)
        payload["operatingSystem"] = _value_or_missing(facts.operating_system)
        if facts.brand:
            payload["publisher"] = {"@type": "Organization", "name": facts.brand}
    else:
        payload["brand"] = {
            "@type": "Brand",
            "name": _value_or_missing(facts.brand),
        }
        payload["sku"] = _value_or_missing(facts.sku)

    payload["offers"] = offer_block

    return json.dumps(payload, indent=2, ensure_ascii=False)


def generate_agent_artifacts(standards: StandardsAuditResult) -> AgentArtifacts:
    """Generate /llms.txt, Markdown mirror, and JSON-LD Product/SoftwareApplication artifacts."""
    return AgentArtifacts(
        llms_txt=generate_llms_txt(standards),
        markdown_mirror=generate_markdown_mirror(standards),
        json_ld_product=generate_json_ld_product(standards),
    )
