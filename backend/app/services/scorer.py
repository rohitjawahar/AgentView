"""Scoring engine combining visual legibility (50%) and LLM comprehension (50%)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.services.standards import StandardsAuditResult

VISUAL_WEIGHT = 0.50
COMPREHENSION_WEIGHT = 0.50


class ComprehensionBreakdown(BaseModel):
    """Point breakdown (0-100) for the Product Fact Extraction / Comprehension score."""

    llms_txt_score: int = Field(ge=0, le=25)
    json_ld_score: int = Field(ge=0, le=25)
    semantic_headings_score: int = Field(ge=0, le=25)
    product_facts_score: int = Field(ge=0, le=25)
    total: int = Field(ge=0, le=100)


class AuditScoreSummary(BaseModel):
    """Final 0-100 scores for an AgentView audit."""

    visual_score: int = Field(ge=0, le=100)
    comprehension_score: int = Field(ge=0, le=100)
    overall_score: int = Field(ge=0, le=100)
    comprehension_breakdown: ComprehensionBreakdown


def _clamp_score(value: float) -> int:
    return max(0, min(100, int(round(value))))


def compute_comprehension_score(standards: StandardsAuditResult) -> ComprehensionBreakdown:
    """Calculate the 0-100 comprehension score across 4 equal 25-point pillars.

    Pillars:
      1. /llms.txt readiness (25 pts)
      2. JSON-LD & OpenGraph structured metadata (25 pts)
      3. Semantic heading hierarchy & AI crawler access (25 pts)
      4. Extractable product, feature, and pricing facts (25 pts)
    """
    # 1. /llms.txt (25 pts)
    llms_pts = 0
    if standards.llms_txt.exists:
        llms_pts += 10
        if standards.llms_txt.has_h1_title:
            llms_pts += 5
        if standards.llms_txt.has_blockquote_summary:
            llms_pts += 5
        if standards.llms_txt.has_h2_link_sections:
            llms_pts += 5

    # 2. JSON-LD structured data + OpenGraph fallback (25 pts)
    json_ld_pts = 0
    valid_blocks = max(0, standards.json_ld.raw_blocks_count - standards.json_ld.invalid_blocks_count)
    if valid_blocks > 0:
        json_ld_pts += 5
    if standards.json_ld.has_product or standards.json_ld.has_software_application:
        json_ld_pts += 10
    if standards.json_ld.has_offer:
        json_ld_pts += 5
    if standards.json_ld.has_organization or (
        bool(standards.open_graph.og_title) and bool(standards.open_graph.og_description)
    ):
        json_ld_pts += 5

    # 3. Semantic headings + AI crawler robots.txt access (25 pts)
    headings_pts = 0
    if standards.headings.has_single_h1:
        headings_pts += 10
    elif standards.headings.h1_count > 1:
        headings_pts += 5

    if standards.headings.has_h2_sections:
        headings_pts += 7
        if standards.headings.h1_precedes_h2:
            headings_pts += 3

    total_ai_agents = len(standards.robots_ai.agent_rules)
    if total_ai_agents > 0:
        allowed_ratio = len(standards.robots_ai.allowed_agents) / total_ai_agents
        headings_pts += int(round(5 * allowed_ratio))
    else:
        headings_pts += 5

    # 4. Extractable product, feature, and pricing facts (25 pts)
    facts_pts = 0
    if standards.facts.product_name:
        facts_pts += 4
    if standards.facts.description:
        facts_pts += 4
    if standards.facts.pricing_signals or standards.facts.price:
        facts_pts += 9
    if len(standards.facts.feature_signals) >= 2:
        facts_pts += 8
    elif len(standards.facts.feature_signals) == 1:
        facts_pts += 4

    total = _clamp_score(llms_pts + json_ld_pts + headings_pts + facts_pts)
    return ComprehensionBreakdown(
        llms_txt_score=llms_pts,
        json_ld_score=json_ld_pts,
        semantic_headings_score=headings_pts,
        product_facts_score=facts_pts,
        total=total,
    )


def compute_overall_score(visual_score: int, comprehension_score: int) -> int:
    """Combine visual_score (50%) and comprehension_score (50%) into overall_score (0-100)."""
    clamped_visual = _clamp_score(visual_score)
    clamped_comp = _clamp_score(comprehension_score)
    return _clamp_score(
        VISUAL_WEIGHT * clamped_visual + COMPREHENSION_WEIGHT * clamped_comp
    )


def score_audit(visual_score: int, standards: StandardsAuditResult) -> AuditScoreSummary:
    """Compute comprehension breakdown and weighted overall score for an audit."""
    clamped_visual = _clamp_score(visual_score)
    breakdown = compute_comprehension_score(standards)
    overall = compute_overall_score(clamped_visual, breakdown.total)
    return AuditScoreSummary(
        visual_score=clamped_visual,
        comprehension_score=breakdown.total,
        overall_score=overall,
        comprehension_breakdown=breakdown,
    )
