"""Pydantic schemas for the AgentView API."""

from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class AuditRequest(BaseModel):
    url: HttpUrl
    viewport: Literal["desktop", "mobile"] = "desktop"


class VisualIssue(BaseModel):
    severity: Literal["P0", "P1", "P2"]
    category: str = Field(min_length=1)
    description: str = Field(min_length=1)
    bbox: list[int]


class AgentArtifacts(BaseModel):
    llms_txt: str
    markdown_mirror: str
    json_ld_product: str


class AuditResponse(BaseModel):
    overall_score: int = Field(ge=0, le=100)
    visual_score: int = Field(ge=0, le=100)
    comprehension_score: int = Field(ge=0, le=100)
    original_image_base64: str = ""
    annotated_image_base64: str
    issues: list[VisualIssue] = Field(default_factory=list)
    artifacts: AgentArtifacts
