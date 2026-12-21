"""Tests for the short-term memory facade (P8-1).

Every test runs against fakeredis (the harness pins ``USE_FAKE_REDIS=true``),
so there is no network and no Redis server.

Covers CLAUDE.md §7.5:
* the conversation list per ticket, oldest first, trimmed and TTL'd;
* the workflow state round-trip;
* the retrieval cache key ``rag:{mode}:{category}:{top_k}:{query}`` with a
  300-second TTL;
* 24-hour TTLs on the two ``memory:*`` namespaces;
* the facade degrading to a miss instead of raising.
"""

from __future__ import annotations

import json

import fakeredis
import pytest

from memory.short_term import (
    CACHE_TTL_SECONDS,
    CONVERSATION_PREFIX,
    CONVERSATION_TTL_SECONDS,
    WORKFLOW_PREFIX,
    WORKFLOW_TTL_SECONDS,
    ShortTermMemory,
    build_cache_key,
    get_short_term_memory,
    reset_short_term_memory,
)


@pytest.fixture
def redis_client() -> fakeredis.FakeRedis:
    """A private fake Redis per test, so no key leaks between tests."""
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def stm(redis_client: fakeredis.FakeRedis) -> ShortTermMemory:
    return ShortTermMemory(redis_client)


# ── Cache key ────────────────────────────────────────────────────────────────


class TestBuildCacheKey:
    def test_matches_the_spec_shape(self):
        assert build_cache_key("hybrid", "billing", 5, "refund seats") == (
            "rag:hybrid:billing:5:refund seats"
        )

    def test_normalises_mode_case_and_query_whitespace(self):
        assert build_cache_key(" HYBRID ", None, 5, "  MFA reset ") == "rag:hybrid:all:5:mfa reset"

    def test_missing_category_is_all(self):
        assert build_cache_key("keyword", None, 3, "q").startswith("rag:keyword:all:3:")

    def test_top_k_is_part_of_the_key(self):
        assert build_cache_key("hybrid", "billing", 5, "q") != build_cache_key(
            "hybrid", "billing", 10, "q"
        )

    def test_query_goes_last_so_colons_in_it_are_safe(self):
        key = build_cache_key("hybrid", "billing", 5, "a:b:c")
        assert key.split(":", 4) == ["rag", "hybrid", "billing", "5", "a:b:c"]


# ── Conversation ─────────────────────────────────────────────────────────────


class TestConversation:
    def test_append_then_read_oldest_first(self, stm):
        stm.append_message("t-1", "customer", "SSO fails for the whole team")
        stm.append_message("t-1", "agent", "Checking the identity provider")

        assert stm.get_conversation("t-1") == [
            {"role": "customer", "content": "SSO fails for the whole team"},
            {"role": "agent", "content": "Checking the identity provider"},
        ]

    def test_keys_live_in_the_memory_namespace(self, stm, redis_client):
        stm.append_message("t-1", "customer", "hi")
        assert redis_client.exists(f"{CONVERSATION_PREFIX}t-1") == 1

    def test_conversation_ttl_is_24_hours(self, stm, redis_client):
        stm.append_message("t-1", "customer", "hi")
        ttl = redis_client.ttl(f"{CONVERSATION_PREFIX}t-1")
        assert 0 < ttl <= CONVERSATION_TTL_SECONDS
        assert CONVERSATION_TTL_SECONDS == 24 * 60 * 60

    def test_append_returns_new_length(self, stm):
        assert stm.append_message("t-1", "customer", "one") == 1
        assert stm.append_message("t-1", "agent", "two") == 2

    def test_list_is_trimmed_to_max_messages(self, stm):
        for i in range(5):
            stm.append_message("t-1", "customer", f"msg-{i}", max_messages=3)
        assert [m["content"] for m in stm.get_conversation("t-1")] == ["msg-2", "msg-3", "msg-4"]

    def test_limit_takes_the_most_recent_turns(self, stm):
        for i in range(4):
            stm.append_message("t-1", "customer", f"msg-{i}")
        assert [m["content"] for m in stm.get_conversation("t-1", limit=2)] == ["msg-2", "msg-3"]

    def test_two_tickets_do_not_share_a_conversation(self, stm):
        stm.append_message("t-1", "customer", "about Acme")
        stm.append_message("t-2", "customer", "about Globex")
        assert stm.get_conversation("t-2") == [{"role": "customer", "content": "about Globex"}]

    def test_clear_removes_the_key(self, stm, redis_client):
        stm.append_message("t-1", "customer", "hi")
        assert stm.clear_conversation("t-1") is True
        assert redis_client.exists(f"{CONVERSATION_PREFIX}t-1") == 0
        assert stm.clear_conversation("t-1") is False

    def test_empty_ticket_id_is_a_no_op(self, stm):
        assert stm.append_message("", "customer", "hi") == 0
        assert stm.get_conversation("") == []

    def test_missing_conversation_is_empty_not_an_error(self, stm):
        assert stm.get_conversation("nope") == []


# ── Workflow state ───────────────────────────────────────────────────────────


class TestWorkflowState:
    def test_round_trip(self, stm):
        state = {
            "ticket_id": "t-1",
            "category": "billing",
            "severity": "medium",
            "completed_nodes": ["understand_ticket"],
        }
        assert stm.save_workflow_state("t-1", state) is True
        assert stm.get_workflow_state("t-1") == state

    def test_state_ttl_is_24_hours(self, stm, redis_client):
        stm.save_workflow_state("t-1", {"ticket_id": "t-1"})
        ttl = redis_client.ttl(f"{WORKFLOW_PREFIX}t-1")
        assert 0 < ttl <= WORKFLOW_TTL_SECONDS
        assert WORKFLOW_TTL_SECONDS == 24 * 60 * 60

    def test_non_serialisable_values_are_stringified_not_raised(self, stm):
        class Opaque:
            def __repr__(self) -> str:
                return "Opaque()"

        assert stm.save_workflow_state("t-1", {"customer": Opaque()}) is True
        assert stm.get_workflow_state("t-1") == {"customer": "Opaque()"}

    def test_missing_state_is_none(self, stm):
        assert stm.get_workflow_state("nope") is None

    def test_corrupt_state_is_none(self, stm, redis_client):
        redis_client.set(f"{WORKFLOW_PREFIX}t-1", "not json at all")
        assert stm.get_workflow_state("t-1") is None

    def test_workflow_state_is_separate_from_the_conversation(self, stm):
        stm.append_message("t-1", "customer", "hello")
        stm.save_workflow_state("t-1", {"category": "billing"})
        assert stm.get_conversation("t-1") != []
        assert stm.get_workflow_state("t-1") == {"category": "billing"}

    def test_clear_removes_the_state(self, stm, redis_client):
        stm.save_workflow_state("t-1", {"ticket_id": "t-1"})
        assert stm.clear_workflow_state("t-1") is True
        assert redis_client.exists(f"{WORKFLOW_PREFIX}t-1") == 0


# ── Retrieval cache ──────────────────────────────────────────────────────────


class TestRetrievalCache:
    def test_round_trip(self, stm):
        key = build_cache_key("hybrid", "billing", 5, "charged for 8 seats")
        evidence = [{"id": "art-1", "title": "Billing", "score": 0.9}]
        assert stm.cache_set(key, evidence) is True
        assert stm.cache_get(key) == evidence

    def test_cache_key_shape_is_stable(self, redis_client):
        key = build_cache_key("hybrid", "billing", 5, "refund")
        stm = ShortTermMemory(redis_client)
        stm.cache_set(key, [{"id": "a"}])
        assert redis_client.exists(key) == 1

    def test_cache_ttl_is_300_seconds(self, stm, redis_client):
        key = build_cache_key("hybrid", None, 5, "mfa")
        stm.cache_set(key, [{"id": "a"}])
        ttl = redis_client.ttl(key)
        assert 0 < ttl <= CACHE_TTL_SECONDS
        assert CACHE_TTL_SECONDS == 300

    def test_miss_returns_none(self, stm):
        assert stm.cache_get(build_cache_key("hybrid", None, 5, "never cached")) is None

    def test_different_mode_is_a_different_entry(self, stm):
        stm.cache_set(build_cache_key("hybrid", None, 5, "q"), [{"id": "hybrid"}])
        assert stm.cache_get(build_cache_key("semantic", None, 5, "q")) is None

    def test_corrupt_entry_is_dropped_and_reads_as_a_miss(self, stm, redis_client):
        key = build_cache_key("hybrid", None, 5, "q")
        redis_client.set(key, "{broken")
        assert stm.cache_get(key) is None
        assert redis_client.exists(key) == 0

    def test_empty_key_is_a_no_op(self, stm):
        assert stm.cache_set("", [{"id": "a"}]) is False
        assert stm.cache_get("") is None


# ── Degradation and singleton ────────────────────────────────────────────────


class _BrokenRedis:
    """A client whose every command raises, standing in for a Redis outage."""

    def __getattr__(self, name: str):
        def _raise(*args: object, **kwargs: object):
            raise ConnectionError("redis is down")

        return _raise


class TestDegradesGracefully:
    @pytest.mark.parametrize(
        ("call", "expected"),
        [
            (lambda m: m.append_message("t-1", "customer", "hi"), 0),
            (lambda m: m.get_conversation("t-1"), []),
            (lambda m: m.clear_conversation("t-1"), False),
            (lambda m: m.save_workflow_state("t-1", {"a": 1}), False),
            (lambda m: m.get_workflow_state("t-1"), None),
            (lambda m: m.clear_workflow_state("t-1"), False),
            (lambda m: m.cache_set("k", [{"id": "a"}]), False),
            (lambda m: m.cache_get("k"), None),
            (lambda m: m.ttl("k"), -1),
            (lambda m: m.clear_all(), 0),
        ],
    )
    def test_no_method_raises_when_redis_is_down(self, call, expected):
        assert call(ShortTermMemory(_BrokenRedis())) == expected


class TestSingleton:
    def setup_method(self):
        reset_short_term_memory()

    def teardown_method(self):
        reset_short_term_memory()

    def test_same_instance_between_calls(self):
        assert get_short_term_memory() is get_short_term_memory()

    def test_reset_builds_a_new_one(self):
        first = get_short_term_memory()
        reset_short_term_memory()
        assert get_short_term_memory() is not first

    def test_clear_all_only_touches_its_own_namespaces(self, redis_client):
        stm = ShortTermMemory(redis_client)
        redis_client.set("ratelimit:127.0.0.1", "1")
        stm.append_message("t-1", "customer", "hi")
        stm.save_workflow_state("t-1", {"a": 1})

        assert stm.clear_all() == 2
        assert redis_client.exists("ratelimit:127.0.0.1") == 1


class TestStoredValuesArePlainJson:
    def test_message_content_survives_a_json_round_trip(self, stm, redis_client):
        stm.append_message("t-1", "customer", "unicode — 中文 — \"quoted\"")
        raw = redis_client.lrange(f"{CONVERSATION_PREFIX}t-1", 0, -1)
        assert json.loads(raw[0])["content"] == "unicode — 中文 — \"quoted\""