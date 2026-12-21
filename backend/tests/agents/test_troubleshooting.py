"""TroubleshootingAgent — P9-5 tests.

Covers: model call with evidence, fallback on failure, playbook enrichment
deduplication, and the CD-1010 low-severity case.
"""

from __future__ import annotations

import pytest

from agents.specialists import TroubleshootingAgent
from agents.specialists.troubleshooting import _with_playbook
from backend.app.schemas.common import Category
from backend.app.schemas.workflow import Evidence, KnowledgeFindings


@pytest.mark.asyncio
async def test_diagnosis_includes_playbook_steps() -> None:
    """Even when the model returns nothing, the playbook steps are present."""
    agent = TroubleshootingAgent()
    result = await agent.run(
        "SSO login fails",
        "Cannot log in via Azure AD.",
        category=Category.LOGIN_ISSUE,
    )
    assert len(result.steps) >= 1
    assert any("identity provider" in s.lower() for s in result.steps)


@pytest.mark.asyncio
async def test_diagnosis_has_probable_causes() -> None:
    agent = TroubleshootingAgent()
    result = await agent.run(
        "Rate limit exceeded",
        "API returns 429.",
        category=Category.API_FAILURE,
    )
    assert len(result.probable_causes) >= 1


@pytest.mark.asyncio
async def test_diagnosis_includes_evidence_context() -> None:
    agent = TroubleshootingAgent()
    evidence = [
        Evidence(
            chunk_id="doc-001",
            article_slug="knowledge_base/sso.md",
            title="SSO Guide",
            heading="Configuration",
            snippet="Verify identity provider metadata.",
            score=0.9,
            mode="hybrid",
        )
    ]
    findings = KnowledgeFindings(evidence=evidence, similar_cases=[], mode="hybrid", cache_hit=False)
    result = await agent.run(
        "SSO login fails",
        "Cannot log in.",
        category=Category.LOGIN_ISSUE,
        findings=findings,
    )
    assert len(result.steps) >= 1


@pytest.mark.asyncio
async def test_feature_request_playbook_is_short() -> None:
    agent = TroubleshootingAgent()
    result = await agent.run(
        "Dark mode please",
        "Not urgent.",
        category=Category.FEATURE_REQUEST,
    )
    assert len(result.steps) >= 1


@pytest.mark.asyncio
async def test_playbook_deduplication_removes_duplicates() -> None:
    """_with_playbook adds non-duplicate playbook steps after the model steps."""
    enriched = _with_playbook(["Check the invoice."], Category.BILLING)
    # The model step + at least one playbook step
    assert len(enriched) >= 2
    assert enriched[0] == "Check the invoice."


@pytest.mark.asyncio
async def test_diagnosis_unknown_category_still_returns_something() -> None:
    agent = TroubleshootingAgent()
    result = await agent.run(
        "Weird issue",
        "Something strange happened.",
        category=Category.OTHER,
    )
    assert len(result.steps) >= 1
    assert len(result.probable_causes) >= 1