"""SupportState and its reducers — P10-1 tests.

Covers (CLAUDE.md §7.3): every node returns a partial dict; ``errors`` and
``completed_nodes`` append; ``token_usage`` sums via ``merge_usage``; typed
slices are last-write-wins; ``initial_state`` seeds a complete first checkpoint.
"""

from __future__ import annotations

from typing import get_type_hints

import pytest

from agents.state import (
    USAGE_KEYS,
    SupportState,
    initial_state,
    merge_errors,
    merge_nodes,
    merge_usage,
    normalise_usage,
)


class TestReducers:
    """The three keys LangGraph merges instead of overwriting."""

    def test_merge_errors_appends_in_order(self) -> None:
        assert merge_errors(["first"], ["second", "third"]) == [
            "first",
            "second",
            "third",
        ]

    def test_merge_errors_drops_exact_duplicates(self) -> None:
        assert merge_errors(["boom"], ["boom", "other"]) == ["boom", "other"]

    def test_merge_errors_keeps_different_reasons_for_same_subject(self) -> None:
        # De-duplication is exact-string only: two nodes failing on the same
        # ticket for different reasons are both real information.
        left = ["knowledge_retrieval: no evidence"]
        right = ["resolution_planning: ungrounded plan"]
        assert merge_errors(left, right) == [*left, *right]

    def test_merge_errors_handles_none(self) -> None:
        assert merge_errors(None, ["a"]) == ["a"]
        assert merge_errors(["a"], None) == ["a"]
        assert merge_errors(None, None) == []

    def test_merge_errors_does_not_mutate_inputs(self) -> None:
        left = ["a"]
        right = ["b"]
        merge_errors(left, right)
        assert left == ["a"]
        assert right == ["b"]

    def test_merge_nodes_appends_and_dedupes(self) -> None:
        # A resumed graph re-entering a node must not show up twice.
        assert merge_nodes(["a", "b"], ["b", "c"]) == ["a", "b", "c"]

    def test_merge_nodes_keeps_run_order(self) -> None:
        # This list is the UI's progress bar; sorting it would lie about order.
        assert merge_nodes(["understand_ticket"], ["classify_severity"]) == [
            "understand_ticket",
            "classify_severity",
        ]

    def test_merge_usage_sums_counters(self) -> None:
        merged = merge_usage(
            {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14,
             "estimated_cost_usd": 0.002},
            {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7,
             "estimated_cost_usd": 0.001},
        )
        assert merged["prompt_tokens"] == 15
        assert merged["completion_tokens"] == 6
        assert merged["total_tokens"] == 21
        assert merged["estimated_cost_usd"] == pytest.approx(0.003)

    def test_merge_usage_computes_missing_total(self) -> None:
        # A provider that reports parts only still yields a correct total.
        merged = merge_usage({"prompt_tokens": 3}, {"completion_tokens": 2})
        assert merged["total_tokens"] == 5

    def test_merge_usage_recomputes_a_stale_reported_total(self) -> None:
        merged = merge_usage({"prompt_tokens": 3, "total_tokens": 1},
                             {"completion_tokens": 2, "total_tokens": 1})
        assert merged["total_tokens"] == 5

    def test_merge_usage_handles_none_and_empty(self) -> None:
        assert merge_usage(None, None)["total_tokens"] == 0
        assert merge_usage(None, {"prompt_tokens": 2})["total_tokens"] == 2
        assert merge_usage({"prompt_tokens": 2}, None)["total_tokens"] == 2

    def test_merge_usage_does_not_mutate_inputs(self) -> None:
        left = {"prompt_tokens": 1, "total_tokens": 1}
        right = {"prompt_tokens": 2, "total_tokens": 2}
        merge_usage(left, right)
        assert left == {"prompt_tokens": 1, "total_tokens": 1}
        assert right == {"prompt_tokens": 2, "total_tokens": 2}

    def test_merge_usage_rounds_cost_to_six_places(self) -> None:
        merged = merge_usage(
            {"estimated_cost_usd": 0.0001234567}, {"estimated_cost_usd": 0.0001234567}
        )
        # Six decimal places keeps sub-cent prices without float dust.
        assert merged["estimated_cost_usd"] == pytest.approx(0.000247)


class TestNormaliseUsage:
    """A provider report is untrusted input: it is coerced, not trusted."""

    def test_fills_missing_counters_with_zero(self) -> None:
        assert normalise_usage({"prompt_tokens": 4}) == {
            "prompt_tokens": 4,
            "completion_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": 0.0,
        }

    def test_drops_non_numeric_values(self) -> None:
        # A bogus "free" for cost is a bad provider response, not a lost run.
        assert normalise_usage({"prompt_tokens": "many"})["prompt_tokens"] == 0

    def test_drops_booleans(self) -> None:
        # bool is an int subclass; True as a token count is a bug, not a 1.
        assert normalise_usage({"prompt_tokens": True})["prompt_tokens"] == 0

    def test_keeps_extra_provider_counters(self) -> None:
        assert normalise_usage({"cache_read_tokens": 12})["cache_read_tokens"] == 12

    def test_none_gives_zeros(self) -> None:
        assert normalise_usage(None)["total_tokens"] == 0

    def test_every_contract_key_is_present(self) -> None:
        assert set(USAGE_KEYS) <= set(normalise_usage(None))


class TestInitialState:
    """The first checkpoint is complete before any node runs."""

    def test_seeds_ticket_identity(self) -> None:
        state = initial_state("ticket-1", "CD-1001")
        assert state["ticket_id"] == "ticket-1"
        assert state["ticket_reference"] == "CD-1001"

    def test_seeds_empty_reducer_fields_explicitly(self) -> None:
        # The UI polls /workflow between create_run and the first node, so it
        # must not read a missing key.
        state = initial_state("ticket-1")
        assert state["errors"] == []
        assert state["completed_nodes"] == []
        assert state["token_usage"]["total_tokens"] == 0

    def test_current_node_starts_unset(self) -> None:
        assert initial_state("ticket-1")["current_node"] is None

    def test_two_runs_do_not_share_the_usage_dict(self) -> None:
        first = initial_state("a")
        second = initial_state("b")
        first["token_usage"]["prompt_tokens"] = 99
        assert second["token_usage"]["prompt_tokens"] == 0


class TestSupportStateShape:
    """The state contract itself: which keys exist and how they are typed."""

    @staticmethod
    def _reducer(key: str):
        # ``from __future__ import annotations`` in agents.state makes every
        # annotation a string, so the Annotated wrappers are resolved first.
        annotations = get_type_hints(SupportState, include_extras=True)
        metadata = getattr(annotations[key], "__metadata__", ())
        return next((item for item in metadata if callable(item)), None)

    def test_reducer_keys_carry_a_merge_function(self) -> None:
        for key in ("errors", "completed_nodes", "token_usage"):
            assert self._reducer(key) is not None, f"{key} has no reducer"

    def test_errors_reducer_is_merge_errors(self) -> None:
        assert self._reducer("errors") is merge_errors

    def test_completed_nodes_reducer_is_merge_nodes(self) -> None:
        assert self._reducer("completed_nodes") is merge_nodes

    def test_token_usage_reducer_is_merge_usage(self) -> None:
        assert self._reducer("token_usage") is merge_usage

    def test_typed_slices_are_optional(self) -> None:
        # A node returns a partial dict, so a slice is absent until its node runs.
        assert "diagnosis" in SupportState.__annotations__
        assert "diagnosis" not in SupportState.__required_keys__

    def test_plain_keys_are_not_reducers(self) -> None:
        # ticket_id is last-write-wins, not cumulative.
        assert self._reducer("ticket_id") is None
        assert self._reducer("current_node") is None

    def test_a_partial_update_is_a_valid_state_subset(self) -> None:
        update = {"diagnosis": None, "completed_nodes": ["troubleshooting"]}
        assert isinstance(update, dict)
        assert set(update) <= set(SupportState.__annotations__)