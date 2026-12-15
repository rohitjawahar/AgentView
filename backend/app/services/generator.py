"""Zero-hallucination generator for /llms.txt, Markdown mirror, and JSON-LD artifacts."""

from __future__ import annotations

import json
from collections import defaultdict

from app.schemas import AgentArtifacts
from app.services.security import sanitize_untrusted_text
from app.services.standards import StandardsAuditResult

MISSING_FIELD_PLACEHOLDER = "[Missing on page - add manually]"
_SECTION_ORDER = ("Product & Pricing", "Documentation", "Key Pages", "Product & Overview")
_MAX_URL_LENGTH = 512


def _or_missing(value: str | None) -> str:
    cleaned = sanitize_untrusted_text(value)
    return cleaned or MISSING_FIELD_PLACEHOLDER


def _sanitize_url(url: str | None) -> str:
    cleaned = sanitize_untrusted_text(url)
    single_line = " ".join(cleaned.splitlines()).strip()
    return single_line[:_MAX_URL_LENGTH]


def _escape_md_link_title(title: str) -> str:
    single_line = " ".join(title.splitlines()).strip()
    return single_line.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _escape_md_link_url(url: str) -> str:
    return (
        url.replace("(", "%28")
        .replace(")", "%29")
        .replace("<", "%3C")
        .replace(">", "%3E")
        .replace(" ", "%20")
        .replace("\t", "%09")
    )


def generate_llms_txt(standards: StandardsAuditResult) -> str:
    """Generate a spec-compliant /llms.txt document following llmstxt.org format."""
    facts = standards.facts
    safe_url = _escape_md_link_url(_sanitize_url(facts.url))
    safe_prices = [p for p in (sanitize_untrusted_text(s) for s in facts.pricing_signals) if p]
    safe_brand = sanitize_untrusted_text(facts.brand)
    lines = [
        f"# {_or_missing(facts.product_name or facts.site_name)}",
        "",
        f"> {_or_missing(facts.description)}",
        "",
        f"- Canonical URL: {safe_url or MISSING_FIELD_PLACEHOLDER}",
        f"- Pricing: {', '.join(safe_prices) if safe_prices else MISSING_FIELD_PLACEHOLDER}",
    ]
    if safe_brand:
        lines.append(f"- Organization / Brand: {safe_brand}")
    lines.append("")

    grouped: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for link in facts.key_links:
        safe_title = _escape_md_link_title(sanitize_untrusted_text(link.title))
        safe_link_url = _escape_md_link_url(_sanitize_url(link.url))
        safe_section = " ".join(sanitize_untrusted_text(link.section).splitlines()).strip() or "Key Pages"
        if safe_title and safe_link_url:
            grouped[safe_section].append((safe_title, safe_link_url))
    if not grouped:
        fallback_title = _escape_md_link_title(
            sanitize_untrusted_text(facts.product_name or facts.site_name) or "Audited Page"
        )
        grouped["Product & Overview"].append((fallback_title, safe_url))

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
    safe_url = _escape_md_link_url(_sanitize_url(facts.url))
    lines = [
        f"# {_or_missing(facts.product_name or facts.site_name)}",
        "",
        f"Source: {safe_url or MISSING_FIELD_PLACEHOLDER}",
        "",
        "## Value Proposition",
        "",
    ]

    safe_desc = sanitize_untrusted_text(facts.description)
    value_blocks = ([safe_desc] if safe_desc else []) + [
        cleaned
        for p in facts.value_prop_paragraphs
        if (cleaned := sanitize_untrusted_text(p)) and cleaned != safe_desc
    ]
    for block in value_blocks or [MISSING_FIELD_PLACEHOLDER]:
        lines.extend([block, ""])

    safe_features = [f for f in (sanitize_untrusted_text(item) for item in facts.feature_signals) if f]
    safe_prices = [p for p in (sanitize_untrusted_text(item) for item in facts.pricing_signals) if p]
    lines.extend(["## Key Features", ""])
    lines.extend(f"- {item}" for item in (safe_features or [MISSING_FIELD_PLACEHOLDER]))
    lines.extend(["", "## Pricing", ""])
    lines.extend(f"- {item}" for item in (safe_prices or [MISSING_FIELD_PLACEHOLDER]))
    lines.append("")

    safe_h2s = [h for h in (sanitize_untrusted_text(h2) for h2 in standards.headings.h2_texts[:12]) if h]
    if safe_h2s:
        lines.extend(["## Page Structure (H2 Outline)", ""])
        lines.extend(f"- {h2}" for h2 in safe_h2s)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_json_ld_product(standards: StandardsAuditResult) -> str:
    """Generate a valid schema.org Product or SoftwareApplication JSON-LD snippet."""
    facts = standards.facts
    safe_url = _sanitize_url(facts.url)
    payload: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": facts.schema_type,
        "name": _or_missing(facts.product_name),
        "description": _or_missing(facts.description),
        "url": safe_url,
        "image": _or_missing(facts.image_url),
    }

    if facts.schema_type == "SoftwareApplication":
        payload["applicationCategory"] = _or_missing(facts.application_category)
        payload["operatingSystem"] = _or_missing(facts.operating_system)
        safe_brand = sanitize_untrusted_text(facts.brand)
        if safe_brand:
            payload["publisher"] = {"@type": "Organization", "name": safe_brand}
    else:
        payload["brand"] = {"@type": "Brand", "name": _or_missing(facts.brand)}
        payload["sku"] = _or_missing(facts.sku)

    payload["offers"] = {
        "@type": "Offer",
        "url": safe_url,
        "price": _or_missing(facts.price),
        "priceCurrency": _or_missing(facts.price_currency),
        "availability": _or_missing(facts.availability),
    }
    raw_json = json.dumps(payload, indent=2, ensure_ascii=False)
    return (
        raw_json.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def generate_agent_artifacts(standards: StandardsAuditResult) -> AgentArtifacts:
    return AgentArtifacts(
        llms_txt=generate_llms_txt(standards),
        markdown_mirror=generate_markdown_mirror(standards),
        json_ld_product=generate_json_ld_product(standards),
    )
