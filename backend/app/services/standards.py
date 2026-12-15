"""HTML standards, structured data, /llms.txt, and robots.txt AI-agent policy parser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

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

_PRICE_RE = re.compile(
    r"(?:(?:\$|€|£|USD\s?|EUR\s?|GBP\s?)\s?\d{1,5}(?:,\d{3})*(?:\.\d{2})?"
    r"(?:\s?(?:/|per)\s?(?:mo|month|yr|year|user|seat|wk|week))?)",
    re.IGNORECASE,
)
_PRICING_CONTEXT_RE = re.compile(
    r"(?:/\s*(?:mo|month|yr|year|user|seat|wk|week)\b|"
    r"\b(?:plan|plans|tier|tiers|pricing|price|priced|"
    r"per\s+(?:month|year|user|seat|unit|transaction)|"
    r"billed\s+(?:monthly|annually|yearly)|free|enterprise|fee|fees|"
    r"starting\s+at|subscription|pro|starter)\b)",
    re.IGNORECASE,
)
_PRICING_CONTEXT_WINDOW = 80
_CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP"}
_SOFTWARE_HINT_RE = re.compile(
    r"\b(saas|api|sdk|cloud|workspace|platform|software|app|dashboard|automation|developer|ai agent)\b",
    re.IGNORECASE,
)
_FEATURE_SECTION_RE = re.compile(
    r"(feature|benefit|capabilit|why|what you get|included|spec|highlight|how it works|plan)",
    re.IGNORECASE,
)
_LINK_BULLET_RE = re.compile(r"^\s*[-*]\s+\[[^\]]+\]\([^)]+\)")


@dataclass
class ExtractedLink:
    title: str
    url: str
    section: str = "Key Pages"


@dataclass
class JsonLdSummary:
    raw_blocks_count: int = 0
    invalid_blocks_count: int = 0
    has_product: bool = False
    has_software_application: bool = False
    has_organization: bool = False
    has_offer: bool = False
    product_data: dict[str, Any] = field(default_factory=dict)
    organization_data: dict[str, Any] = field(default_factory=dict)
    offer_data: dict[str, Any] = field(default_factory=dict)


@dataclass
class OpenGraphData:
    og_title: str | None = None
    og_description: str | None = None
    og_image: str | None = None
    og_site_name: str | None = None
    page_title: str | None = None
    meta_description: str | None = None


@dataclass
class HeadingHierarchy:
    h1_texts: list[str] = field(default_factory=list)
    h2_texts: list[str] = field(default_factory=list)
    h1_precedes_h2: bool = False

    @property
    def h1_count(self) -> int:
        return len(self.h1_texts)

    @property
    def h2_count(self) -> int:
        return len(self.h2_texts)

    @property
    def has_single_h1(self) -> bool:
        return len(self.h1_texts) == 1

    @property
    def has_h2_sections(self) -> bool:
        return len(self.h2_texts) >= 1


@dataclass
class ExtractedFacts:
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
    pricing_signals: list[str] = field(default_factory=list)
    feature_signals: list[str] = field(default_factory=list)
    value_prop_paragraphs: list[str] = field(default_factory=list)
    key_links: list[ExtractedLink] = field(default_factory=list)


@dataclass
class LlmsTxtCheck:
    exists: bool = False
    has_h1_title: bool = False
    has_blockquote_summary: bool = False
    has_h2_link_sections: bool = False
    is_valid: bool = False


@dataclass
class RobotsAiCheck:
    exists: bool = False
    agent_rules: dict[str, Literal["allowed", "disallowed"]] = field(default_factory=dict)
    allowed_agents: list[str] = field(default_factory=list)


@dataclass
class StandardsAuditResult:
    url: str
    json_ld: JsonLdSummary
    open_graph: OpenGraphData
    headings: HeadingHierarchy
    facts: ExtractedFacts
    llms_txt: LlmsTxtCheck
    robots_ai: RobotsAiCheck


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if item and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _flatten_json_ld(payload: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            nodes.extend(_flatten_json_ld(item))
    elif isinstance(payload, dict):
        if isinstance(payload.get("@graph"), list):
            nodes.extend(_flatten_json_ld(payload["@graph"]))
        nodes.append(payload)
        for key in ("offers", "mainEntity", "itemOffered", "publisher", "manufacturer"):
            nested = payload.get(key)
            if isinstance(nested, (dict, list)):
                nodes.extend(_flatten_json_ld(nested))
    return nodes


def parse_json_ld(soup: BeautifulSoup) -> JsonLdSummary:
    scripts = soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)})
    summary = JsonLdSummary(raw_blocks_count=len(scripts))

    for script in scripts:
        raw = (script.string or script.get_text() or "").strip()
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = None
        if parsed is None:
            summary.invalid_blocks_count += 1
            continue

        for node in _flatten_json_ld(parsed):
            raw_type = node.get("@type")
            types = [
                t.split("/")[-1]
                for t in ([raw_type] if isinstance(raw_type, str) else raw_type or [])
                if isinstance(t, str)
            ]
            if "Product" in types:
                summary.has_product = True
                summary.product_data = summary.product_data or node
            if "SoftwareApplication" in types:
                summary.has_software_application = True
                summary.product_data = summary.product_data or node
            if "Organization" in types:
                summary.has_organization = True
                summary.organization_data = summary.organization_data or node
            if "Offer" in types or "AggregateOffer" in types:
                summary.has_offer = True
                summary.offer_data = summary.offer_data or node

    return summary


def parse_open_graph(soup: BeautifulSoup) -> OpenGraphData:
    def meta(key: str) -> str | None:
        pattern = re.compile(f"^{re.escape(key)}$", re.I)
        tag = soup.find("meta", attrs={"property": pattern}) or soup.find("meta", attrs={"name": pattern})
        return _clean(tag.get("content")) or None if tag and tag.get("content") else None

    title_tag = soup.find("title")
    return OpenGraphData(
        og_title=meta("og:title"),
        og_description=meta("og:description"),
        og_image=meta("og:image"),
        og_site_name=meta("og:site_name"),
        page_title=_clean(title_tag.get_text()) or None if title_tag else None,
        meta_description=meta("description"),
    )


def parse_headings(soup: BeautifulSoup) -> HeadingHierarchy:
    h1s: list[str] = []
    h2s: list[str] = []
    first_h1 = first_h2 = None

    for idx, tag in enumerate(soup.find_all(["h1", "h2"])):
        text = _clean(tag.get_text(" ", strip=True))
        if not text:
            continue
        if tag.name == "h1":
            h1s.append(text)
            if first_h1 is None:
                first_h1 = idx
        else:
            h2s.append(text)
            if first_h2 is None:
                first_h2 = idx

    return HeadingHierarchy(
        h1_texts=h1s,
        h2_texts=h2s,
        h1_precedes_h2=first_h1 is not None and (first_h2 is None or first_h1 < first_h2),
    )


def _extract_facts(
    soup: BeautifulSoup,
    url: str,
    json_ld: JsonLdSummary,
    og: OpenGraphData,
    headings: HeadingHierarchy,
) -> ExtractedFacts:
    for noise in soup(["script", "style", "noscript", "svg", "template"]):
        noise.decompose()

    main = soup.find("main") or soup.find("article") or soup.body or soup
    prod = json_ld.product_data
    org_name = _clean(json_ld.organization_data.get("name"))

    product_name = (
        _clean(prod.get("name"))
        or (headings.h1_texts[0] if headings.h1_texts else None)
        or og.og_title
        or og.page_title
    )
    site_name = og.og_site_name or org_name or urlparse(url).netloc or None

    paragraphs = _dedupe([
        text
        for p in main.find_all("p")
        if not p.find_parent(["nav", "footer", "header"])
        and 25 <= len(text := _clean(p.get_text(" ", strip=True))) <= 500
    ])[:4]

    description = (
        _clean(prod.get("description"))
        or og.og_description
        or og.meta_description
        or (paragraphs[0] if paragraphs else None)
    )

    raw_img = prod.get("image")
    ld_img = (
        raw_img
        if isinstance(raw_img, str)
        else raw_img[0]
        if isinstance(raw_img, list) and raw_img and isinstance(raw_img[0], str)
        else raw_img.get("url")
        if isinstance(raw_img, dict) and isinstance(raw_img.get("url"), str)
        else None
    )
    raw_image_candidate = (ld_img or og.og_image or "").strip()
    if raw_image_candidate:
        candidate = urljoin(url, raw_image_candidate)
        image_url = candidate if urlparse(candidate).scheme.lower() in {"http", "https"} else None
    else:
        image_url = None

    raw_brand = prod.get("brand")
    brand = (
        _clean(raw_brand.get("name") if isinstance(raw_brand, dict) else raw_brand)
        or org_name
        or None
    )
    sku = _clean(prod.get("sku")) or None

    # Pricing (JSON-LD Offer + visible text)
    offer = json_ld.offer_data
    raw_price = offer.get("price") if offer.get("price") is not None else offer.get("lowPrice")
    price = _clean(raw_price) or None
    price_currency = _clean(offer.get("priceCurrency")).upper() or None
    availability = _clean(offer.get("availability")) or None

    pricing_signals: list[str] = []
    if price:
        pricing_signals.append(f"{price_currency} {price}".strip() if price_currency else price)

    block_tags = {"p", "li", "td", "dd", "div"}
    for el in main.find_all(block_tags):
        if el.find_parent(["nav", "footer", "header"]):
            continue
        # Only inspect leaf blocks (skip outer wrapper divs that contain child blocks)
        if el.name == "div" and el.find(block_tags):
            continue
        block_text = _clean(el.get_text(" ", strip=True))
        if not block_text:
            continue
        parent_sec = el.find_parent(["section", "article"])
        sec_heading = _clean(parent_sec.find(["h2", "h3"]).get_text()) if parent_sec and parent_sec.find(["h2", "h3"]) else ""
        sec_is_pricing = bool(sec_heading and _PRICING_CONTEXT_RE.search(sec_heading))
        for match in _PRICE_RE.finditer(block_text):
            start = max(0, match.start() - _PRICING_CONTEXT_WINDOW)
            end = min(len(block_text), match.end() + _PRICING_CONTEXT_WINDOW)
            if sec_is_pricing or _PRICING_CONTEXT_RE.search(block_text[start:end]):
                pricing_signals.append(_clean(match.group(0)))
    pricing_signals = _dedupe(pricing_signals)[:8]

    if price is None and pricing_signals:
        first_price = pricing_signals[0]
        num_match = re.search(r"\d{1,5}(?:,\d{3})*(?:\.\d{2})?", first_price)
        price = num_match.group(0).replace(",", "") if num_match else None
        if not price_currency:
            price_currency = next((code for sym, code in _CURRENCY_SYMBOLS.items() if sym in first_price), None)
            if not price_currency:
                curr_match = re.search(r"\b(USD|EUR|GBP)\b", first_price, re.I)
                price_currency = curr_match.group(1).upper() if curr_match else None

    # Features (main content bullets)
    features: list[str] = []
    for li in main.find_all("li"):
        if li.find_parent(["nav", "footer", "header"]):
            continue
        text = _clean(li.get_text(" ", strip=True))
        links = li.find_all("a")
        if not (8 <= len(text) <= 220):
            continue
        if len(links) == 1 and _clean(links[0].get_text(" ", strip=True)) == text:
            continue
        parent = li.find_parent(["section", "div", "article"])
        heading = parent.find(["h2", "h3"]) if parent else None
        if (heading and _FEATURE_SECTION_RE.search(_clean(heading.get_text()))) or len(text.split()) >= 3:
            features.append(text)
        if len(features) >= 12:
            break
    features = _dedupe(features)[:8]

    # Key links for /llms.txt
    key_links: list[ExtractedLink] = []
    seen_urls: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in {"http", "https"} or abs_url in seen_urls:
            continue
        title = _clean(a.get_text(" ", strip=True)) or _clean(a.get("aria-label"))
        if not (2 <= len(title) <= 100):
            continue
        seen_urls.add(abs_url)
        path = parsed.path.lower()
        section = (
            "Documentation"
            if any(k in path for k in ("doc", "guide", "api", "reference", "help"))
            else "Product & Pricing"
            if any(k in path for k in ("pric", "plan", "product", "feature", "shop", "catalog"))
            else "Key Pages"
        )
        key_links.append(ExtractedLink(title=title, url=abs_url, section=section))
        if len(key_links) >= 15:
            break

    schema_type: Literal["Product", "SoftwareApplication"] = (
        "SoftwareApplication"
        if (json_ld.has_software_application and not json_ld.has_product)
        or (not json_ld.has_product and bool(_SOFTWARE_HINT_RE.search(f"{product_name or ''} {description or ''}")))
        else "Product"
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
        application_category=_clean(prod.get("applicationCategory")) or None,
        operating_system=_clean(prod.get("operatingSystem")) or None,
        price=price,
        price_currency=price_currency,
        availability=availability,
        pricing_signals=pricing_signals,
        feature_signals=features,
        value_prop_paragraphs=paragraphs,
        key_links=key_links,
    )


def validate_llms_txt(exists: bool, content: str | None) -> LlmsTxtCheck:
    if not exists or not content or not content.strip():
        return LlmsTxtCheck(exists=exists)

    has_h1 = has_blockquote = in_h2 = has_h2_links = False
    for line in (ln.strip() for ln in content.splitlines() if ln.strip()):
        if not has_h1 and re.match(r"^#\s+\S+", line):
            has_h1 = True
        elif not has_blockquote and re.match(r"^>\s+\S+", line):
            has_blockquote = True
        elif re.match(r"^##\s+\S+", line):
            in_h2 = True
        elif in_h2 and _LINK_BULLET_RE.match(line):
            has_h2_links = True

    return LlmsTxtCheck(
        exists=True,
        has_h1_title=has_h1,
        has_blockquote_summary=has_blockquote,
        has_h2_link_sections=has_h2_links,
        is_valid=has_h1 and has_blockquote and has_h2_links,
    )


def analyze_robots_txt_for_ai(
    exists: bool,
    status_code: int | None = None,
    content: str | None = None,
    ai_agents: tuple[str, ...] = COMMON_AI_USER_AGENTS,
) -> RobotsAiCheck:
    """Evaluate robots.txt root access for common AI crawlers using stdlib RobotFileParser."""
    del status_code  # kept for caller compatibility
    if not exists or not content:
        return RobotsAiCheck(
            exists=exists,
            agent_rules={agent: "allowed" for agent in ai_agents},
            allowed_agents=list(ai_agents),
        )

    parser = RobotFileParser()
    parser.parse(content.splitlines())
    rules: dict[str, Literal["allowed", "disallowed"]] = {
        agent: ("allowed" if parser.can_fetch(agent, "/") else "disallowed")
        for agent in ai_agents
    }
    return RobotsAiCheck(
        exists=True,
        agent_rules=rules,
        allowed_agents=[agent for agent, state in rules.items() if state == "allowed"],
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
    """Run HTML standards, structured data, /llms.txt, and robots.txt analysis."""
    soup = BeautifulSoup(html or "", "html.parser")
    json_ld = parse_json_ld(soup)
    open_graph = parse_open_graph(soup)
    headings = parse_headings(soup)
    facts = _extract_facts(soup, url, json_ld, open_graph, headings)

    return StandardsAuditResult(
        url=url,
        json_ld=json_ld,
        open_graph=open_graph,
        headings=headings,
        facts=facts,
        llms_txt=validate_llms_txt(llms_txt_exists, llms_txt_content),
        robots_ai=analyze_robots_txt_for_ai(
            exists=robots_txt_exists,
            status_code=robots_txt_status,
            content=robots_txt_content,
        ),
    )
