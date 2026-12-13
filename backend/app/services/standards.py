"""HTML standards, structured data, /llms.txt, and robots.txt AI-agent policy parser."""

from __future__ import annotations

import json
import re
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

COMMON_AI_USER_AGENTS: tuple[str, ...] = (
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "anthropic-ai",
    "PerplexityBot",
    "Google-Extended",
    "CCBot",
)

TARGET_JSON_LD_TYPES: frozenset[str] = frozenset(
    {"Product", "SoftwareApplication", "Organization", "Offer"}
)

_PRICE_REGEX = re.compile(
    r"(?:(?:\$|€|£|USD\s?|EUR\s?|GBP\s?)\s?\d{1,5}(?:,\d{3})*(?:\.\d{2})?"
    r"(?:\s?(?:/|per)\s?(?:mo|month|yr|year|user|seat|wk|week))?)",
    re.IGNORECASE,
)

_CURRENCY_SYMBOL_MAP: dict[str, str] = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
}

_SOFTWARE_HINT_REGEX = re.compile(
    r"\b(saas|api|sdk|cloud|workspace|platform|software|app|dashboard|automation|developer|ai agent)\b",
    re.IGNORECASE,
)

_FEATURE_SECTION_REGEX = re.compile(
    r"(feature|benefit|capabilit|why|what you get|included|spec|highlight|how it works|plan)",
    re.IGNORECASE,
)


class ExtractedLink(BaseModel):
    """A link extracted from the page for /llms.txt generation."""

    title: str
    url: str
    section: str = "Key Links"


class JsonLdSummary(BaseModel):
    """Summary of JSON-LD structured data blocks extracted from HTML."""

    raw_blocks_count: int = 0
    invalid_blocks_count: int = 0
    detected_types: list[str] = Field(default_factory=list)
    has_product: bool = False
    has_software_application: bool = False
    has_organization: bool = False
    has_offer: bool = False
    product_data: dict[str, Any] = Field(default_factory=dict)
    organization_data: dict[str, Any] = Field(default_factory=dict)
    offer_data: dict[str, Any] = Field(default_factory=dict)


class OpenGraphData(BaseModel):
    """OpenGraph and core HTML meta tags extracted from the page."""

    og_title: str | None = None
    og_description: str | None = None
    og_type: str | None = None
    og_url: str | None = None
    og_image: str | None = None
    og_site_name: str | None = None
    page_title: str | None = None
    meta_description: str | None = None


class HeadingHierarchy(BaseModel):
    """H1 and H2 semantic heading structure extracted from the page."""

    h1_texts: list[str] = Field(default_factory=list)
    h2_texts: list[str] = Field(default_factory=list)
    h1_count: int = 0
    h2_count: int = 0
    has_single_h1: bool = False
    has_h2_sections: bool = False
    h1_precedes_h2: bool = False


class ExtractedFacts(BaseModel):
    """Ground-truth facts extracted strictly from the page (never invented)."""

    url: str
    site_name: str | None = None
    product_name: str | None = None
    description: str | None = None
    image_url: str | None = None
    brand: str | None = None
    sku: str | None = None
    schema_type: Literal["Product", "SoftwareApplication"] = "Product"
    application_category: str | None = None
    operating_system: str | None = None
    price: str | None = None
    price_currency: str | None = None
    availability: str | None = None
    pricing_signals: list[str] = Field(default_factory=list)
    feature_signals: list[str] = Field(default_factory=list)
    value_prop_paragraphs: list[str] = Field(default_factory=list)
    key_links: list[ExtractedLink] = Field(default_factory=list)


class LlmsTxtCheck(BaseModel):
    """Validation result for /llms.txt per llmstxt.org specification."""

    exists: bool = False
    has_h1_title: bool = False
    has_blockquote_summary: bool = False
    has_h2_link_sections: bool = False
    is_valid: bool = False
    h1_title: str | None = None
    blockquote_summary: str | None = None
    section_count: int = 0
    link_count: int = 0


class RobotsAiCheck(BaseModel):
    """Evaluation of robots.txt rules for common AI crawler user-agents."""

    exists: bool = False
    status_code: int | None = None
    agent_rules: dict[str, Literal["allowed", "disallowed"]] = Field(default_factory=dict)
    allowed_agents: list[str] = Field(default_factory=list)
    blocked_agents: list[str] = Field(default_factory=list)


class StandardsAuditResult(BaseModel):
    """Aggregated result of HTML standards, /llms.txt, and robots.txt analysis."""

    url: str
    json_ld: JsonLdSummary
    open_graph: OpenGraphData
    headings: HeadingHierarchy
    facts: ExtractedFacts
    llms_txt: LlmsTxtCheck
    robots_ai: RobotsAiCheck


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = item.lower()
        if item and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _normalize_types(raw_type: Any) -> list[str]:
    if isinstance(raw_type, str):
        return [raw_type.split("/")[-1]]
    if isinstance(raw_type, list):
        types: list[str] = []
        for entry in raw_type:
            if isinstance(entry, str):
                types.append(entry.split("/")[-1])
        return types
    return []


def _flatten_json_ld_nodes(payload: Any) -> list[dict[str, Any]]:
    """Recursively flatten JSON-LD dicts, arrays, and @graph containers."""
    nodes: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            nodes.extend(_flatten_json_ld_nodes(item))
    elif isinstance(payload, dict):
        if "@graph" in payload and isinstance(payload["@graph"], list):
            nodes.extend(_flatten_json_ld_nodes(payload["@graph"]))
        nodes.append(payload)
        # Also traverse nested Offer/Brand/Organization objects under known properties
        for nested_key in ("offers", "mainEntity", "itemOffered", "publisher", "manufacturer"):
            nested = payload.get(nested_key)
            if isinstance(nested, (dict, list)):
                nodes.extend(_flatten_json_ld_nodes(nested))
    return nodes


def parse_json_ld(soup: BeautifulSoup) -> JsonLdSummary:
    """Parse all <script type='application/ld+json'> blocks for target schema types."""
    scripts = soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)})
    summary = JsonLdSummary(raw_blocks_count=len(scripts))
    detected: list[str] = []

    for script in scripts:
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            summary.invalid_blocks_count += 1
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            summary.invalid_blocks_count += 1
            continue

        for node in _flatten_json_ld_nodes(parsed):
            node_types = _normalize_types(node.get("@type"))
            for t in node_types:
                if t not in detected:
                    detected.append(t)

            if "Product" in node_types:
                summary.has_product = True
                if not summary.product_data:
                    summary.product_data = node
            if "SoftwareApplication" in node_types:
                summary.has_software_application = True
                if not summary.product_data:
                    summary.product_data = node
            if "Organization" in node_types:
                summary.has_organization = True
                if not summary.organization_data:
                    summary.organization_data = node
            if "Offer" in node_types or "AggregateOffer" in node_types:
                summary.has_offer = True
                if not summary.offer_data:
                    summary.offer_data = node

    summary.detected_types = detected
    return summary


def parse_open_graph(soup: BeautifulSoup) -> OpenGraphData:
    """Extract OpenGraph meta tags plus title and meta description."""

    def _meta_content(prop_or_name: str) -> str | None:
        tag = soup.find("meta", attrs={"property": re.compile(f"^{re.escape(prop_or_name)}$", re.I)})
        if tag is None:
            tag = soup.find("meta", attrs={"name": re.compile(f"^{re.escape(prop_or_name)}$", re.I)})
        if tag and tag.get("content"):
            cleaned = _clean_text(str(tag["content"]))
            return cleaned or None
        return None

    title_tag = soup.find("title")
    page_title = _clean_text(title_tag.get_text()) if title_tag else None

    return OpenGraphData(
        og_title=_meta_content("og:title"),
        og_description=_meta_content("og:description"),
        og_type=_meta_content("og:type"),
        og_url=_meta_content("og:url"),
        og_image=_meta_content("og:image"),
        og_site_name=_meta_content("og:site_name"),
        page_title=page_title or None,
        meta_description=_meta_content("description"),
    )


def parse_headings(soup: BeautifulSoup) -> HeadingHierarchy:
    """Extract H1/H2 hierarchy and ordering information."""
    heading_tags = soup.find_all(["h1", "h2"])
    h1_texts: list[str] = []
    h2_texts: list[str] = []
    first_h1_idx: int | None = None
    first_h2_idx: int | None = None

    for idx, tag in enumerate(heading_tags):
        text = _clean_text(tag.get_text(" ", strip=True))
        if not text:
            continue
        if tag.name == "h1":
            h1_texts.append(text)
            if first_h1_idx is None:
                first_h1_idx = idx
        elif tag.name == "h2":
            h2_texts.append(text)
            if first_h2_idx is None:
                first_h2_idx = idx

    h1_precedes_h2 = (
        first_h1_idx is not None and (first_h2_idx is None or first_h1_idx < first_h2_idx)
    )

    return HeadingHierarchy(
        h1_texts=h1_texts,
        h2_texts=h2_texts,
        h1_count=len(h1_texts),
        h2_count=len(h2_texts),
        has_single_h1=(len(h1_texts) == 1),
        has_h2_sections=(len(h2_texts) >= 1),
        h1_precedes_h2=h1_precedes_h2,
    )


def _extract_price_and_currency_from_text(price_text: str) -> tuple[str | None, str | None]:
    currency: str | None = None
    for sym, code in _CURRENCY_SYMBOL_MAP.items():
        if sym in price_text:
            currency = code
            break
    if currency is None:
        code_match = re.search(r"\b(USD|EUR|GBP)\b", price_text, re.IGNORECASE)
        if code_match:
            currency = code_match.group(1).upper()

    num_match = re.search(r"\d{1,5}(?:,\d{3})*(?:\.\d{2})?", price_text)
    numeric_price = num_match.group(0).replace(",", "") if num_match else None
    return numeric_price, currency


def _extract_facts(
    soup: BeautifulSoup,
    url: str,
    json_ld: JsonLdSummary,
    og: OpenGraphData,
    headings: HeadingHierarchy,
) -> ExtractedFacts:
    """Extract ground-truth product facts, pricing signals, features, and links from DOM + JSON-LD."""
    # Make a cleaned copy of body text without script/style/svg noise
    content_soup = BeautifulSoup(str(soup), "lxml")
    for noise in content_soup(["script", "style", "noscript", "svg", "template"]):
        noise.decompose()

    main_root = content_soup.find("main") or content_soup.find("article") or content_soup.body or content_soup

    # Product / page name priority: JSON-LD -> H1 -> og:title -> <title>
    ld_name = _clean_text(str(json_ld.product_data.get("name", ""))) if json_ld.product_data else ""
    product_name = (
        ld_name
        or (headings.h1_texts[0] if headings.h1_texts else None)
        or og.og_title
        or og.page_title
    )

    # Site name priority: og:site_name -> Organization.name -> hostname
    org_name = (
        _clean_text(str(json_ld.organization_data.get("name", "")))
        if json_ld.organization_data
        else ""
    )
    parsed_host = urlparse(url).netloc or None
    site_name = og.og_site_name or org_name or parsed_host

    # Description priority: JSON-LD -> og:description -> meta description -> first main paragraph
    ld_desc = (
        _clean_text(str(json_ld.product_data.get("description", "")))
        if json_ld.product_data
        else ""
    )

    value_prop_paragraphs: list[str] = []
    for p in main_root.find_all("p"):
        if p.find_parent(["nav", "footer", "header"]):
            continue
        p_text = _clean_text(p.get_text(" ", strip=True))
        if 25 <= len(p_text) <= 500:
            value_prop_paragraphs.append(p_text)
        if len(value_prop_paragraphs) >= 4:
            break
    value_prop_paragraphs = _dedupe_preserve_order(value_prop_paragraphs)

    description = (
        ld_desc
        or og.og_description
        or og.meta_description
        or (value_prop_paragraphs[0] if value_prop_paragraphs else None)
    )

    # Image URL
    ld_image_raw = json_ld.product_data.get("image") if json_ld.product_data else None
    ld_image: str | None = None
    if isinstance(ld_image_raw, str):
        ld_image = ld_image_raw
    elif isinstance(ld_image_raw, list) and ld_image_raw and isinstance(ld_image_raw[0], str):
        ld_image = ld_image_raw[0]
    elif isinstance(ld_image_raw, dict) and isinstance(ld_image_raw.get("url"), str):
        ld_image = ld_image_raw["url"]
    image_url = ld_image or og.og_image
    if image_url:
        image_url = urljoin(url, image_url)

    # Brand & SKU from JSON-LD
    brand: str | None = None
    if json_ld.product_data:
        raw_brand = json_ld.product_data.get("brand")
        if isinstance(raw_brand, str):
            brand = _clean_text(raw_brand) or None
        elif isinstance(raw_brand, dict) and raw_brand.get("name"):
            brand = _clean_text(str(raw_brand["name"])) or None
    if not brand and org_name:
        brand = org_name

    sku: str | None = None
    if json_ld.product_data and json_ld.product_data.get("sku"):
        sku = _clean_text(str(json_ld.product_data["sku"])) or None

    # Pricing signals (JSON-LD Offer + visible page text)
    pricing_signals: list[str] = []
    price: str | None = None
    price_currency: str | None = None
    availability: str | None = None

    if json_ld.offer_data:
        raw_price = json_ld.offer_data.get("price") or json_ld.offer_data.get("lowPrice")
        raw_currency = json_ld.offer_data.get("priceCurrency")
        raw_avail = json_ld.offer_data.get("availability")
        if raw_price is not None and str(raw_price).strip() != "":
            price = str(raw_price).strip()
        if raw_currency:
            price_currency = str(raw_currency).strip().upper()
        if raw_avail:
            availability = str(raw_avail).strip()
        if price:
            formatted = f"{price_currency} {price}".strip() if price_currency else price
            pricing_signals.append(formatted)

    visible_text = _clean_text(main_root.get_text(" ", strip=True))
    for match in _PRICE_REGEX.findall(visible_text):
        cleaned_price = _clean_text(match)
        if cleaned_price:
            pricing_signals.append(cleaned_price)
    pricing_signals = _dedupe_preserve_order(pricing_signals)[:8]

    if price is None and pricing_signals:
        extracted_num, extracted_curr = _extract_price_and_currency_from_text(pricing_signals[0])
        price = extracted_num
        price_currency = price_currency or extracted_curr

    # Feature signals (bullets in main content, prioritizing feature-labeled sections)
    feature_signals: list[str] = []
    for li in main_root.find_all("li"):
        if li.find_parent(["nav", "footer", "header"]):
            continue
        # Skip pure navigation links inside lists
        links_in_li = li.find_all("a")
        li_text = _clean_text(li.get_text(" ", strip=True))
        if not li_text or len(li_text) < 8 or len(li_text) > 220:
            continue
        if len(links_in_li) == 1 and _clean_text(links_in_li[0].get_text(" ", strip=True)) == li_text:
            continue

        # Check if parent section has feature hint, or accept clean content bullets
        parent_section = li.find_parent(["section", "div", "article"])
        heading = parent_section.find(["h2", "h3"]) if parent_section else None
        heading_text = _clean_text(heading.get_text(" ", strip=True)) if heading else ""
        if _FEATURE_SECTION_REGEX.search(heading_text) or len(li_text.split()) >= 3:
            feature_signals.append(li_text)
        if len(feature_signals) >= 12:
            break
    feature_signals = _dedupe_preserve_order(feature_signals)[:8]

    # Key links for /llms.txt sections (absolute HTTP(S) links with meaningful anchor text)
    key_links: list[ExtractedLink] = []
    seen_urls: set[str] = set()
    for a in content_soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(url, href)
        parsed_link = urlparse(abs_url)
        if parsed_link.scheme not in {"http", "https"}:
            continue
        anchor_text = _clean_text(a.get_text(" ", strip=True)) or _clean_text(
            str(a.get("aria-label") or "")
        )
        if not anchor_text or len(anchor_text) < 2 or len(anchor_text) > 100:
            continue
        if abs_url in seen_urls:
            continue
        seen_urls.add(abs_url)

        path_lower = parsed_link.path.lower()
        if any(k in path_lower for k in ("doc", "guide", "api", "reference", "help")):
            section = "Documentation"
        elif any(k in path_lower for k in ("pric", "plan", "product", "feature", "shop", "catalog")):
            section = "Product & Pricing"
        else:
            section = "Key Pages"

        key_links.append(ExtractedLink(title=anchor_text, url=abs_url, section=section))
        if len(key_links) >= 15:
            break

    # Schema type selection (SoftwareApplication vs Product)
    schema_type: Literal["Product", "SoftwareApplication"] = "Product"
    if json_ld.has_software_application and not json_ld.has_product:
        schema_type = "SoftwareApplication"
    elif not json_ld.has_product and _SOFTWARE_HINT_REGEX.search(
        f"{product_name or ''} {description or ''}"
    ):
        schema_type = "SoftwareApplication"

    application_category = (
        _clean_text(str(json_ld.product_data.get("applicationCategory", ""))) or None
        if json_ld.product_data
        else None
    )
    operating_system = (
        _clean_text(str(json_ld.product_data.get("operatingSystem", ""))) or None
        if json_ld.product_data
        else None
    )

    return ExtractedFacts(
        url=url,
        site_name=site_name,
        product_name=product_name,
        description=description,
        image_url=image_url,
        brand=brand,
        sku=sku,
        schema_type=schema_type,
        application_category=application_category,
        operating_system=operating_system,
        price=price,
        price_currency=price_currency,
        availability=availability,
        pricing_signals=pricing_signals,
        feature_signals=feature_signals,
        value_prop_paragraphs=value_prop_paragraphs,
        key_links=key_links,
    )


def validate_llms_txt(exists: bool, content: str | None) -> LlmsTxtCheck:
    """Validate /llms.txt structure against llmstxt.org conventions."""
    if not exists or not content or not content.strip():
        return LlmsTxtCheck(exists=exists)

    lines = [line.rstrip() for line in content.splitlines()]
    h1_title: str | None = None
    blockquote_summary: str | None = None
    section_count = 0
    link_count = 0
    in_h2_section = False
    section_has_links = False

    link_bullet_re = re.compile(r"^\s*[-*]\s+\[[^\]]+\]\([^)]+\)")

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if h1_title is None and re.match(r"^#\s+\S+", stripped):
            h1_title = stripped[2:].strip()
            continue
        if blockquote_summary is None and re.match(r"^>\s+\S+", stripped):
            blockquote_summary = stripped[1:].strip()
            continue
        if re.match(r"^##\s+\S+", stripped):
            section_count += 1
            in_h2_section = True
            continue
        if in_h2_section and link_bullet_re.match(stripped):
            link_count += 1
            section_has_links = True

    has_h1 = h1_title is not None
    has_blockquote = blockquote_summary is not None
    has_h2_links = section_count >= 1 and section_has_links

    return LlmsTxtCheck(
        exists=True,
        has_h1_title=has_h1,
        has_blockquote_summary=has_blockquote,
        has_h2_link_sections=has_h2_links,
        is_valid=(has_h1 and has_blockquote and has_h2_links),
        h1_title=h1_title,
        blockquote_summary=blockquote_summary,
        section_count=section_count,
        link_count=link_count,
    )


def analyze_robots_txt_for_ai(
    exists: bool,
    status_code: int | None,
    content: str | None,
    ai_agents: tuple[str, ...] = COMMON_AI_USER_AGENTS,
) -> RobotsAiCheck:
    """Parse robots.txt rules and evaluate root access for common AI crawlers."""
    if not exists or not content:
        rules: dict[str, Literal["allowed", "disallowed"]] = {
            agent: "allowed" for agent in ai_agents
        }
        return RobotsAiCheck(
            exists=exists,
            status_code=status_code,
            agent_rules=rules,
            allowed_agents=list(ai_agents),
            blocked_agents=[],
        )

    # Parse into user-agent rule groups per RFC 9309
    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    seen_rule_in_group = False

    for raw_line in content.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = [part.strip() for part in line.split(":", 1)]
        field_lower = field.lower()

        if field_lower == "user-agent":
            if seen_rule_in_group and current_agents:
                groups.append((current_agents, current_rules))
                current_agents = []
                current_rules = []
                seen_rule_in_group = False
            if value:
                current_agents.append(value.lower())
        elif field_lower in {"allow", "disallow"} and current_agents:
            current_rules.append((field_lower, value))
            seen_rule_in_group = True

    if current_agents:
        groups.append((current_agents, current_rules))

    def _is_agent_allowed(agent_name: str) -> bool:
        agent_lower = agent_name.lower()
        # Exact agent match takes precedence over wildcard '*'
        matched_rules: list[tuple[str, str]] = []
        for group_agents, group_rules in groups:
            if agent_lower in group_agents:
                matched_rules.extend(group_rules)

        if not matched_rules:
            for group_agents, group_rules in groups:
                if "*" in group_agents:
                    matched_rules.extend(group_rules)

        if not matched_rules:
            return True

        # Longest matching path rule for root "/" wins (Allow wins ties)
        best_len = -1
        best_allow = True
        for directive, path in matched_rules:
            if not path:
                # Empty "Disallow:" means allow all
                if directive == "disallow" and best_len < 0:
                    best_allow = True
                continue
            if path == "/" or "/".startswith(path):
                path_len = len(path)
                is_allow = directive == "allow"
                if path_len > best_len or (path_len == best_len and is_allow):
                    best_len = path_len
                    best_allow = is_allow
        return best_allow

    agent_rules: dict[str, Literal["allowed", "disallowed"]] = {}
    allowed_agents: list[str] = []
    blocked_agents: list[str] = []

    for agent in ai_agents:
        if _is_agent_allowed(agent):
            agent_rules[agent] = "allowed"
            allowed_agents.append(agent)
        else:
            agent_rules[agent] = "disallowed"
            blocked_agents.append(agent)

    return RobotsAiCheck(
        exists=True,
        status_code=status_code,
        agent_rules=agent_rules,
        allowed_agents=allowed_agents,
        blocked_agents=blocked_agents,
    )


def analyze_standards(
    *,
    html: str,
    url: str,
    llms_txt_exists: bool = False,
    llms_txt_content: str | None = None,
    robots_txt_exists: bool = False,
    robots_txt_status: int | None = None,
    robots_txt_content: str | None = None,
) -> StandardsAuditResult:
    """Run full HTML standards, structured data, /llms.txt, and robots.txt analysis."""
    soup = BeautifulSoup(html or "", "lxml")

    json_ld = parse_json_ld(soup)
    open_graph = parse_open_graph(soup)
    headings = parse_headings(soup)
    facts = _extract_facts(soup, url, json_ld, open_graph, headings)
    llms_txt = validate_llms_txt(llms_txt_exists, llms_txt_content)
    robots_ai = analyze_robots_txt_for_ai(
        exists=robots_txt_exists,
        status_code=robots_txt_status,
        content=robots_txt_content,
    )

    return StandardsAuditResult(
        url=url,
        json_ld=json_ld,
        open_graph=open_graph,
        headings=headings,
        facts=facts,
        llms_txt=llms_txt,
        robots_ai=robots_ai,
    )
