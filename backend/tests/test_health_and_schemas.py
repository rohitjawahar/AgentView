"""Smoke tests for the AgentView health endpoint and Pydantic schemas."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.schemas import AgentArtifacts, AuditRequest, AuditResponse, VisualIssue

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "agentview-api"


def test_audit_request_validation() -> None:
    req = AuditRequest(url="https://example.com/product", viewport="mobile")
    assert str(req.url) == "https://example.com/product"
    assert req.viewport == "mobile"

    with pytest.raises(ValidationError):
        AuditRequest(url="not-a-valid-url", viewport="desktop")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        AuditRequest(url="https://example.com", viewport="tablet")  # type: ignore[arg-type]


def test_audit_response_schema() -> None:
    issue = VisualIssue(
        severity="P0",
        category="overlay_obstruction",
        description="Cookie modal blocks primary Add to Cart CTA.",
        bbox=[120, 340, 480, 220],
    )
    artifacts = AgentArtifacts(
        llms_txt="# Example Store\n> Product catalog",
        markdown_mirror="# Example Product\n\nPrice: $49.00",
        json_ld_product='{"@context":"https://schema.org","@type":"Product","name":"Example"}',
    )
    result = AuditResponse(
        overall_score=78,
        visual_score=72,
        comprehension_score=84,
        annotated_image_base64="iVBORw0KGgo=",
        issues=[issue],
        artifacts=artifacts,
    )

    assert result.overall_score == 78
    assert result.issues[0].severity == "P0"
    assert result.issues[0].bbox == [120, 340, 480, 220]
    assert result.artifacts.llms_txt.startswith("# Example Store")
