"""KnowledgeAgent — P9-4 tests.

Mocks the ``search_docs`` tool in the registry so no vector store is needed.
"""

from __future__ import annotations

import pytest

from agents.specialists import KnowledgeAgent
from backend.app.tools.registry import ToolRegistry


def _make_registry(*, hits: list[dict] | None = None) -> ToolRegistry:
    """A registry with a canned ``search_docs`` returning the given hits.

    The real ``search_docs`` tool is an async function that takes ``query`` and
    ``top_k`` as keyword arguments (the registry calls ``fn(**args)``).  It
    returns a list of dicts with keys ``id``, ``source``, ``title``, ``heading``,
    ``snippet``, ``score`` — which ``_to_evidence`` maps to the Evidence model.
    """
    if hits is None:
        hits = [
            {
                "id": "doc-001",
                "title": "SSO Configuration Guide",
                "snippet": "To configure SSO, verify the identity provider metadata matches.",
                "score": 0.89,
                "source": "knowledge_base/sso.md",
            },
            {
                "id": "doc-002",
                "title": "Rate Limits",
                "snippet": "The API rate limit is 100 requests per minute for pro plans.",
                "score": 0.72,
                "source": "knowledge_base/api_rate_limits.md",
            },
        ]

    async def search_docs(query: str, top_k: int = 5) -> list[dict]:
        results = [
            h for h in hits
            if query.lower() in h["snippet"].lower() or query.lower() in h["title"].lower()
        ]
        return results[:top_k]

    reg = ToolRegistry()
    reg.register("search_docs", "Search knowledge base documents", search_docs)
    return reg


@pytest.mark.asyncio
async def test_returns_evidence_for_matching_query() -> None:
    agent = KnowledgeAgent(registry=_make_registry())
    result = await agent.run(query="SSO configuration", subject="SSO login fails")
    assert len(result.evidence) >= 1
    titles = [e.title for e in result.evidence]
    assert "SSO Configuration Guide" in titles


@pytest.mark.asyncio
async def test_returns_empty_evidence_for_no_match() -> None:
    reg = _make_registry(hits=[])  # no hits at all
    agent = KnowledgeAgent(registry=reg)
    result = await agent.run(query="zzz_nonexistent_zzz", subject="Nothing")
    assert len(result.evidence) == 0
    assert len(result.similar_cases) == 0


@pytest.mark.asyncio
async def test_similar_cases_list_is_at_most_3() -> None:
    agent = KnowledgeAgent(registry=_make_registry())
    result = await agent.run(query="billing refund", subject="Refund request")
    assert len(result.similar_cases) <= 3


@pytest.mark.asyncio
async def test_evidence_limit_respected() -> None:
    many_hits = [
        {
            "id": f"doc-{i:03d}",
            "title": f"Doc {i}",
            "snippet": f"content {i}",
            "score": 0.5,
            "source": "kb/doc.md",
        }
        for i in range(20)
    ]
    agent = KnowledgeAgent(registry=_make_registry(hits=many_hits))
    result = await agent.run(query="content", subject="Many docs")
    assert len(result.evidence) <= 5  # TOP_K default


@pytest.mark.asyncio
async def test_similar_cases_are_deduplicated() -> None:
    agent = KnowledgeAgent(registry=_make_registry())
    result = await agent.run(query="refund", subject="Refund request")
    # All similar case references should be unique
    refs = [c.reference for c in result.similar_cases]
    assert len(refs) == len(set(refs))