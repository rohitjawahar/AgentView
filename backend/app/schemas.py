"""Pydantic schemas for the AgentView API."""

from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class AuditRequest(BaseModel):
    """Request payload for initiating an AgentView page audit."""

    url: HttpUrl = Field(
        ...,
        description="Public HTTP(S) URL of the page to audit.",
    )
    viewport: Literal["desktop", "mobile"] = Field(
        default="desktop",
        description="Target browser viewport profile for rendering and vision analysis.",
    )


class VisualIssue(BaseModel):
    """A visual or interaction blocker detected for vision-based AI agents."""

    severity: Literal["P0", "P1", "P2"] = Field(
        ...,
        description="Issue priority: P0 (blocker), P1 (major degradation), or P2 (minor).",
    )
    category: str = Field(
        ...,
        min_length=1,
        description="Issue category (e.g., overlay_obstruction, low_contrast, small_tap_target).",
    )
    description: str = Field(
        ...,
        min_length=1,
        description="Human- and PM-readable explanation of the issue and its impact on agents.",
    )
    bbox: list[int] = Field(
        ...,
        description="Bounding box coordinates [x, y, width, height] in pixels.",
    )


class AgentArtifacts(BaseModel):
    """Generated machine-readable artifacts to improve LLM comprehension."""

    llms_txt: str = Field(
        ...,
        description="Generated /llms.txt content summarizing site structure and key links.",
    )
    markdown_mirror: str = Field(
        ...,
        description="Clean semantic Markdown representation of the page content.",
    )
    json_ld_product: str = Field(
        ...,
        description="Serialized schema.org/Product JSON-LD script content.",
    )


class AuditResponse(BaseModel):
    """Complete audit report returned by AgentView."""

    overall_score: int = Field(
        ...,
        ge=0,
        le=100,
        description="Weighted composite Agent-Readiness Score (0-100).",
    )
    visual_score: int = Field(
        ...,
        ge=0,
        le=100,
        description="Agent Visual Legibility Score (0-100).",
    )
    comprehension_score: int = Field(
        ...,
        ge=0,
        le=100,
        description="Product Fact Extraction Score (0-100).",
    )
    original_image_base64: str = Field(
        default="",
        description="Base64-encoded original PNG screenshot captured prior to CV annotation.",
    )
    annotated_image_base64: str = Field(
        ...,
        description="Base64-encoded PNG screenshot annotated with detected issue bounding boxes.",
    )
    issues: list[VisualIssue] = Field(
        default_factory=list,
        description="Prioritized list of visual issues detected on the page.",
    )
    artifacts: AgentArtifacts = Field(
        ...,
        description="Generated /llms.txt, Markdown mirror, and JSON-LD Product artifacts.",
    )
