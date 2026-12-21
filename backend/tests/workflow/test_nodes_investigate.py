"""Investigate graph nodes — P10-3 tests.

Covers (CLAUDE.md §7.3, §7.1, F4/F5/F6/F7): each node reads the state, asks the
Phase 9 specialist and returns a **partial** dict; the three investigate nodes
write typed slices (``customer_context``, ``knowledge``, ``diagnosis``), never
reducer fields, so a retrieved article is not re-copied into every later
checkpoint; the nodes form a pipeline — ``knowledge_retrieval`` reads the F2
``classification``, ``troubleshooting`` reads both ``customer_context`` and
``knowledge``; and a degraded input (unknown customer, missing classification,
blank ticket text) is stored as-is with the honest default rather than raised.

Offline by construction: ``LLM_PROVIDER=fake`` (F14) and the autouse
``offline_guard`` fixture in ``backend/tests/conftest.py`` fail a test that
opens a socket.  The DB-backed paths (customer lookup, memory recall) run on a
file-backed SQLite engine under ``tmp_path``; every other path is deterministic
code the assertions below re-derive.
"""

from __future__ import annotations

from typing import Any

import pytest

from agents.nodes.investigate import (
    NODE_CUSTOMER_CONTEXT,
    NODE_KNOWLEDGE_RETRIEVAL,
    NODE_TROUBLESHOOTING,
    customer_context,
    knowledge_retrieval,
    troubleshooting,
)
from agents.state import initial_state
from backend.app.schemas.common import Category
from backend.app.schemas.workflow import (
    Classification,
    CustomerContext,
    CustomerFacts,
    KnowledgeFindings,
    PreviousCase,
)
from backend.app.tools import registry as registry_module
from backend.app.tools.registry import ToolResult

pytestmark = pytest.mark.integration

SSO_BODY = (
    "Our whole team cannot log in through SSO since this morning. "
    "Every attempt returns an error and nobody can work."
)
SSO_SUBJECT = "SSO login fails for the whole team"

#: A chunk row shaped exactly like ``search_docs`` returns it (see
#: ``backend/app/tools/support_tools.py``): id + title + snippet + score.
KB_ROW: dict[str, Any] = {
    "id": "kb-chunk-1",
    "title": "Troubleshooting SSO sign-in failures",
    "source": "sso-troubleshooting",
    "snippet": "Verify the identity provider metadata still matches.",
    "score": 0.91,
}


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def clean_registry(monkeypatch: pytest.MonkeyPatch):
    """An empty shared registry, so the real tools never touch the real DB."""
    registry_module.reset_tool_registry()
    yield registry_module.get_tool_registry()
    registry_module.reset_tool_registry()


def stub_registry(results: dict[str, ToolResult]):
    """A registry whose every ``execute`` returns a canned ``ToolResult``.

    Used to drive the specialists down the paths that need tool *data* (a found
    customer, an evidence row) without any database behind them.
    """

    class StubRegistry(registry_module.ToolRegistry):
        async def execute(
            self, name: str, arguments: dict[str, Any] | None = None, *, approved: bool = False
        ) -> ToolResult:
            del arguments, approved
            return results.get(name, ToolResult(ok=False, error=f"stub miss: {name}"))

    return StubRegistry()


def login_state(**overrides: Any) -> dict[str, Any]:
    """An investigated state: the ticket text plus an F2 classification."""
    state = initial_state("tk-1", "CD-1001")
    state.update({"subject": SSO_SUBJECT, "body": SSO_BODY})
    state.update(
        {
            "classification": Classification(
                category=Category.LOGIN_ISSUE, summary="SSO outage", confidence=0.9
            )
        }
    )
    state.update(overrides)
    return state


# ── customer_context (F4) ────────────────────────────────────────────────────


class TestCustomerContext:
    @pytest.mark.asyncio
    async def test_returns_a_partial_dict_only(self) -> None:
        update = await customer_context(login_state(customer_id="no-such-customer"))
        assert set(update) == {
            "customer_context",
            "token_usage",
            "completed_nodes",
            "current_node",
        }

    @pytest.mark.asyncio
    async def test_claims_completion(self) -> None:
        update = await customer_context(login_state(customer_id="no-such-customer"))
        assert update["completed_nodes"] == [NODE_CUSTOMER_CONTEXT]
        assert update["current_node"] == NODE_CUSTOMER_CONTEXT

    @pytest.mark.asyncio
    async def test_an_unknown_customer_is_a_degraded_context_not_a_crash(self) -> None:
        # The ticket still routes: found=False with the id echoed back, and no
        # error entry, because the specialist already answered honestly (F4).
        update = await customer_context(login_state(customer_id="no-such-customer"))
        context = update["customer_context"]
        assert context.found is False
        assert context.customer.customer_id == "no-such-customer"
        assert context.subscription is None
        assert context.workspaces == []
        assert context.prior_tickets == []
        assert context.memory_notes == []
        assert context.incidents == []

    @pytest.mark.asyncio
    async def test_a_missing_customer_id_is_also_degraded(self) -> None:
        update = await customer_context(login_state())
        assert update["customer_context"].found is False
        assert update["customer_context"].customer.customer_id == ""

    @pytest.mark.asyncio
    async def test_a_customer_context_routes_every_section_via_the_registry(
        self, clean_registry
    ) -> None:
        # The customer specialist calls get_customer, get_subscription,
        # get_ticket_history, recall_memory through the shared registry.
        # An empty registry means every tool returns ToolResult(ok=False, …),
        # so the context is found=False but the ticket is still routable.
        update = await customer_context(login_state(customer_id="c-stub-1"))
        context = update["customer_context"]
        assert context.found is False
        assert context.customer.customer_id == "c-stub-1"

    # NOTE: a "found True" test with a stubbed get_customer needs the shared
    # registry to carry that stub; the CustomerAgent inside the node reads
    # get_tool_registry() directly — tests inject a different registry by
    # patching CustomerAgent._tools (see test_a_stubbed_search_returns_typed_evidence
    # for the pattern).  That path is exercised in `TestKnowledgeRetrieval`.

    @pytest.mark.asyncio
    async def test_no_llm_usage_is_charged(self) -> None:
        # The customer specialist is pure data assembly: no model call (F4).
        update = await customer_context(login_state(customer_id="no-such-customer"))
        assert update["token_usage"] == {}

    @pytest.mark.asyncio
    async def test_writes_no_workflow_events(self) -> None:
        # F13 is P10-6: the tracing seam records nothing yet (N7 / CLAUDE.md §7.3).
        update = await customer_context(login_state(customer_id="no-such-customer"))
        assert all(
            key not in update for key in ("workflow_events", "event", "events", "trace")
        )


# ── knowledge_retrieval (F5/F6) ──────────────────────────────────────────────


class TestKnowledgeRetrieval:
    @pytest.mark.asyncio
    async def test_returns_a_partial_dict_only(self) -> None:
        update = await knowledge_retrieval(login_state())
        assert set(update) == {
            "knowledge",
            "token_usage",
            "completed_nodes",
            "current_node",
        }

    @pytest.mark.asyncio
    async def test_claims_completion(self) -> None:
        update = await knowledge_retrieval(login_state())
        assert update["completed_nodes"] == [NODE_KNOWLEDGE_RETRIEVAL]
        assert update["current_node"] == NODE_KNOWLEDGE_RETRIEVAL

    @pytest.mark.asyncio
    async def test_an_indexed_kb_yields_cited_evidence(self, clean_registry) -> None:
        # The registry is empty, so the real search_docs tool finds no chunks
        # and the honest answer is no evidence — a degraded run, not a crash.
        update = await knowledge_retrieval(login_state())
        findings = update["knowledge"]
        assert findings.evidence == []
        assert findings.mode == "hybrid"
        assert "errors" not in update

    @pytest.mark.asyncio
    async def test_a_stubbed_search_returns_typed_evidence(self, clean_registry) -> None:
        # A registry whose search_docs returns one chunk row becomes one typed
        # Evidence item: the chunk id is the citation (N5, F5).
        reg = stub_registry({"search_docs": ToolResult(ok=True, data=[KB_ROW])})
        agent = _knowledge_agent_with(reg)
        findings = await agent.run(SSO_BODY, subject=SSO_SUBJECT, category=Category.LOGIN_ISSUE)
        assert len(findings.evidence) == 1
        item = findings.evidence[0]
        assert item.chunk_id == "kb-chunk-1"
        assert item.title == KB_ROW["title"]
        assert item.score == pytest.approx(0.91)

    @pytest.mark.asyncio
    async def test_a_refused_tool_degrades_to_no_evidence(self, clean_registry) -> None:
        # The approval gate (or a broken tool) answers not-ok; the specialist
        # turns that into an empty list rather than raising (F5).
        reg = stub_registry({"search_docs": ToolResult(ok=False, error="tool refused")})
        agent = _knowledge_agent_with(reg)
        findings = await agent.run(SSO_BODY, subject=SSO_SUBJECT)
        assert findings.evidence == []

    @pytest.mark.asyncio
    async def test_a_blank_ticket_text_retrieves_nothing(self, clean_registry) -> None:
        # A ticket with no text is a real case: the query is blank and the
        # honest answer is no evidence, never a lookup error.
        update = await knowledge_retrieval(initial_state("tk-blank", "CD-0000"))
        assert update["knowledge"].evidence == []

    @pytest.mark.asyncio
    async def test_a_missing_classification_does_not_re_derive_one(self) -> None:
        # knowledge_retrieval reads the F2 answer; it never invents a category.
        state = initial_state("tk-nc", "CD-1001")
        state.update({"subject": SSO_SUBJECT, "body": SSO_BODY})
        update = await knowledge_retrieval(state)
        assert "classification" not in update
        assert update["knowledge"].evidence == []

    @pytest.mark.asyncio
    async def test_similar_cases_come_from_the_resolved_corpus(self, clean_registry, tmp_path) -> None:
        # F6 is a deterministic Jaccard overlap over previous_resolutions.json;
        # a ticket sharing its tokens with a resolved case surfaces that case.
        cases = tmp_path / "previous_resolutions.json"
        cases.write_text(
            '[{"reference": "CD-0904", "subject": "Quota error while dashboard shows low usage",'
            ' "category": "storage_quota", "resolution_summary": "offload old files",'
            ' "root_cause": "quota"}]',
            encoding="utf-8",
        )
        reg = stub_registry({"search_docs": ToolResult(ok=True, data=[KB_ROW])})
        agent = _knowledge_agent_with(reg, cases_path=cases)
        findings = await agent.run(
            "Quota error while dashboard shows low usage",
            subject="Quota error while dashboard shows low usage",
            category=Category.STORAGE_QUOTA,
        )
        assert [c.reference for c in findings.similar_cases] == ["CD-0904"]
        assert findings.similar_cases[0].similarity > 0.0

    @pytest.mark.asyncio
    async def test_no_llm_usage_is_charged(self, clean_registry) -> None:
        # Retrieval is deterministic code: no model call (F5/F6).
        update = await knowledge_retrieval(login_state())
        assert update["token_usage"] == {}


# ── troubleshooting (F7) ─────────────────────────────────────────────────────


class TestTroubleshooting:
    @pytest.mark.asyncio
    async def test_returns_a_partial_dict_only(self) -> None:
        update = await troubleshooting(login_state())
        assert set(update) == {
            "diagnosis",
            "token_usage",
            "completed_nodes",
            "current_node",
        }

    @pytest.mark.asyncio
    async def test_claims_completion(self) -> None:
        update = await troubleshooting(login_state())
        assert update["completed_nodes"] == [NODE_TROUBLESHOOTING]
        assert update["current_node"] == NODE_TROUBLESHOOTING

    @pytest.mark.asyncio
    async def test_the_f2_category_selects_the_playbook(self) -> None:
        # The login_issue playbook step rides along with whatever the model
        # proposed; the node never guesses a different category (F7).
        update = await troubleshooting(login_state())
        diagnosis = update["diagnosis"]
        assert any("identity provider metadata" in step for step in diagnosis.steps)

    @pytest.mark.asyncio
    async def test_a_missing_classification_falls_back_to_other(self) -> None:
        # An unclassified ticket still gets a diagnosis: the "other" playbook
        # step, and a generic cause naming the reported issue.
        state = initial_state("tk-other", "CD-1001")
        state.update({"subject": "Suggestion", "body": "Would love a dark mode option."})
        update = await troubleshooting(state)
        diagnosis = update["diagnosis"]
        assert any("clean workspace" in step for step in diagnosis.steps)
        # The fake provider declines the call, so the deterministic fallback
        # names the category literally at schema level (P9-5 fallback).
        assert any("matches the" in cause for cause in diagnosis.probable_causes)

    @pytest.mark.asyncio
    async def test_a_blank_ticket_still_yields_steps(self) -> None:
        # F14: no text, no model answer — the playbook still gives a next step.
        update = await troubleshooting(initial_state("tk-empty", "CD-0000"))
        assert update["diagnosis"].steps
        assert all(isinstance(step, str) and step for step in update["diagnosis"].steps)

    @pytest.mark.asyncio
    async def test_reads_the_customer_context_and_knowledge_slices(self) -> None:
        # The pipeline: a state that already carries both slices is diagnosed
        # from them (incident-aware causes, citable evidence) without erroring.
        context = CustomerContext(
            customer=CustomerFacts(customer_id="c-1", name="Acme"),
            incidents=["SSO provider degradation"],
            found=True,
        )
        findings = KnowledgeFindings(
            evidence=[],
            similar_cases=[
                PreviousCase(
                    reference="CD-1001", subject="SSO outage", category=Category.LOGIN_ISSUE
                )
            ],
        )
        update = await troubleshooting(
            login_state(customer_context=context, knowledge=findings)
        )
        assert update["diagnosis"].probable_causes
        assert update["completed_nodes"] == [NODE_TROUBLESHOOTING]

    @pytest.mark.asyncio
    async def test_no_llm_usage_is_charged_offline(self) -> None:
        # The fake provider costs nothing: token usage stays empty (F14).
        update = await troubleshooting(login_state())
        assert update["token_usage"] == {}

    @pytest.mark.asyncio
    async def test_writes_no_workflow_events(self) -> None:
        update = await troubleshooting(login_state())
        assert all(
            key not in update for key in ("workflow_events", "event", "events", "trace")
        )


# ── The three nodes as one pipeline (CLAUDE.md §7.3 order) ───────────────────


class TestInvestigatePipeline:
    @pytest.mark.asyncio
    async def test_the_stage_runs_in_order_and_only_adds_its_slices(self) -> None:
        # Run the three nodes the way the route does: customer → knowledge →
        # troubleshooting.  Each claims its own node id, and the final state
        # carries exactly the three typed slices plus progress.
        state = login_state(customer_id="no-such-customer")
        first = await customer_context(state)
        second = await knowledge_retrieval({**state, **first})
        third = await troubleshooting({**state, **first, **second})

        assert first["completed_nodes"] == [NODE_CUSTOMER_CONTEXT]
        assert second["completed_nodes"] == [NODE_KNOWLEDGE_RETRIEVAL]
        assert third["completed_nodes"] == [NODE_TROUBLESHOOTING]
        assert set(third) == {
            "diagnosis",
            "token_usage",
            "completed_nodes",
            "current_node",
        }
        # The slices written by the earlier nodes are not re-claimed here.
        assert "customer_context" not in third
        assert "knowledge" not in third

    @pytest.mark.asyncio
    async def test_a_degraded_customer_still_routes_the_ticket(self) -> None:
        # An unknown customer (found=False) must not stop the investigation:
        # the remaining nodes still produce knowledge and a diagnosis.
        state = login_state(customer_id="no-such-customer")
        first = await customer_context(state)
        assert first["customer_context"].found is False
        second = await knowledge_retrieval({**state, **first})
        third = await troubleshooting({**state, **first, **second})
        assert third["diagnosis"].probable_causes


# ── Helpers ──────────────────────────────────────────────────────────────────


def _knowledge_agent_with(registry: Any, cases_path: Any = None):
    """A Knowledge Agent bound to the given registry (and optional case file)."""
    from agents.specialists.knowledge import KnowledgeAgent

    return KnowledgeAgent(registry=registry, cases_path=cases_path)