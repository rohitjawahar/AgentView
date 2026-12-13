"""Scoring engine combining visual legibility (50%) and LLM comprehension (50%)."""

from __future__ import annotations

from dataclasses import dataclass

from app.services.standards import StandardsAuditResult


@dataclass
class ComprehensionBreakdown:
    llms_txt_score: int
    json_ld_score: int
    semantic_headings_score: int
    product_facts_score: int
    total: int


@dataclass
class AuditScoreSummary:
    visual_score: int
    comprehension_score: int
    overall_score: int
    comprehension_breakdown: ComprehensionBreakdown


def compute_comprehension_score(standards: StandardsAuditResult) -> ComprehensionBreakdown:
    """Calculate the 0-100 comprehension score across four 25-point pillars."""
    llms = standards.llms_txt
    llms_pts = (
        10 + 5 * llms.has_h1_title + 5 * llms.has_blockquote_summary + 5 * llms.has_h2_link_sections
        if llms.exists
        else 0
    )

    ld, og = standards.json_ld, standards.open_graph
    json_ld_pts = (
        (5 if ld.raw_blocks_count > ld.invalid_blocks_count else 0)
        + (10 if ld.has_product or ld.has_software_application else 0)
        + (5 if ld.has_offer else 0)
        + (5 if ld.has_organization or (bool(og.og_title) and bool(og.og_description)) else 0)
    )

    h = standards.headings
    total_agents = len(standards.robots_ai.agent_rules)
    bot_pts = round(5 * len(standards.robots_ai.allowed_agents) / total_agents) if total_agents else 5
    headings_pts = (
        (10 if h.has_single_h1 else (5 if h.h1_count > 1 else 0))
        + (7 + (3 if h.h1_precedes_h2 else 0) if h.has_h2_sections else 0)
        + bot_pts
    )

    f = standards.facts
    facts_pts = (
        (4 if f.product_name else 0)
        + (4 if f.description else 0)
        + (9 if f.pricing_signals or f.price else 0)
        + (8 if len(f.feature_signals) >= 2 else (4 if len(f.feature_signals) == 1 else 0))
    )

    total = max(0, min(100, llms_pts + json_ld_pts + headings_pts + facts_pts))
    return ComprehensionBreakdown(llms_pts, json_ld_pts, headings_pts, facts_pts, total)


def compute_overall_score(visual_score: int, comprehension_score: int) -> int:
    """Combine visual_score (50%) and comprehension_score (50%) into overall_score (0-100)."""
    v = max(0, min(100, int(round(visual_score))))
    c = max(0, min(100, int(round(comprehension_score))))
    return max(0, min(100, int(round(0.5 * v + 0.5 * c))))


def score_audit(
    visual_score: int,
    standards: StandardsAuditResult,
    *,
    is_blocked: bool = False,
) -> AuditScoreSummary:
    if is_blocked:
        return AuditScoreSummary(
            visual_score=0,
            comprehension_score=0,
            overall_score=0,
            comprehension_breakdown=ComprehensionBreakdown(0, 0, 0, 0, 0),
        )
    v = max(0, min(100, int(round(visual_score))))
    breakdown = compute_comprehension_score(standards)
    return AuditScoreSummary(
        visual_score=v,
        comprehension_score=breakdown.total,
        overall_score=compute_overall_score(v, breakdown.total),
        comprehension_breakdown=breakdown,
    )
