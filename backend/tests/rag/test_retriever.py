"""P5-3 · Hybrid retriever — tests.

Covers CLAUDE.md §8 retrieval:

- ``reciprocal_rank_fusion`` (k=60): agreement beats either list, exact
  scores, empty lists.
- ``KeywordIndex``: BM25 ranks exact terms, empty query scores nothing.
- ``heuristic_rerank``: category match and title overlap boost; order stable.
- ``one_per_article``: each article contributes its single best chunk.
- ``HybridRetriever``: all three modes, Evidence shape, degradation when one
  path fails, failing reranker never crashes, invalid mode raises.
- ``get_retriever`` factory.
- End-to-end over the real 15-article KB: hit-rate@3 for the key queries
  (PLAN_PHASE.md Phase 5 exit criteria).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.core.config import Settings
from rag.embeddings import FakeEmbeddings
from rag.ingest import index_chunks
from rag.loaders import load_article_files
from rag.retriever import (
    DEFAULT_LIMIT,
    MODE_HYBRID,
    MODE_KEYWORD,
    MODE_SEMANTIC,
    RRF_K,
    DocumentStore,
    Evidence,
    HybridRetriever,
    KeywordIndex,
    get_retriever,
    heuristic_rerank,
    identity_reranker,
    one_per_article,
    reciprocal_rank_fusion,
    tokenize,
)
from rag.vector_store import Document, InMemoryVectorStore, SearchHit


def _settings(**overrides: object) -> Settings:
    """Settings with the offline test defaults plus ``overrides``."""
    base: dict[str, object] = {
        "EMBEDDING_PROVIDER": "fake",
        "EMBEDDING_DIMENSIONS": 384,
        "VECTOR_STORE": "memory",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _doc(doc_id: str, text: str, *, title: str | None = None, category: str | None = None) -> Document:
    """A store document with the metadata the retriever cites from.

    The embedding is the document text's own fingerprint — cosine(
    embed(text), embed(text)) == 1, so test documents are always findable
    by the semantic path regardless of how coarse the fake provider is.
    """
    slug = doc_id.split("//")[1].split("#")[0]
    return Document(
        id=doc_id,
        text=text,
        embedding=FakeEmbeddings().embed_text(text),
        metadata={
            "article_id": slug,
            "title": title or slug,
            "heading": "",
            "category": category,
            "tags": [],
            "source": doc_id,
        },
    )


@pytest.fixture
def emb() -> FakeEmbeddings:
    return FakeEmbeddings()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A copy of the real sample data (tests must not write into it)."""
    source = Path("sample_data")
    target = tmp_path / "sample_data"
    (target / "knowledge_base").mkdir(parents=True)
    for md in sorted((source / "knowledge_base").glob("*.md")):
        (target / "knowledge_base" / md.name).write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
    return target


@pytest.fixture
def retriever(emb: FakeEmbeddings) -> HybridRetriever:
    """Retriever over the real 15-article KB, indexed offline."""
    from rag.ingest import build_chunks

    store = InMemoryVectorStore(emb)
    index_chunks(build_chunks(load_article_files(Path("sample_data"))), store, emb)
    return HybridRetriever(store, emb)


# ── reciprocal_rank_fusion ───────────────────────────────────────────────


class TestReciprocalRankFusion:
    def test_score_is_sum_of_inverse_ranks(self) -> None:
        fused = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])
        assert fused["a"] == pytest.approx(1.0 / (RRF_K + 1))
        assert fused["b"] == pytest.approx(1.0 / (RRF_K + 1) + 1.0 / (RRF_K + 2))
        assert fused["c"] == pytest.approx(1.0 / (RRF_K + 2))

    def test_agreement_beats_single_list_top(self) -> None:
        fused = reciprocal_rank_fusion([["a", "b", "c"], ["a", "d"]])
        assert fused["a"] == max(fused.values())

    def test_custom_k(self) -> None:
        fused = reciprocal_rank_fusion([["a"]], k=10)
        assert fused["a"] == pytest.approx(1.0 / 11)

    def test_empty_lists(self) -> None:
        assert reciprocal_rank_fusion([]) == {}
        assert reciprocal_rank_fusion([[], []]) == {}


# ── KeywordIndex ─────────────────────────────────────────────────────────


class TestKeywordIndex:
    def test_exact_term_ranks_first(self) -> None:
        docs = [
            _doc("kb://rate-limits#s0", "API returns HTTP 429 too many requests"),
            _doc("kb://passwords#s0", "Reset your password after MFA attempts"),
        ]
        index = KeywordIndex(docs)
        hits = index.search("HTTP 429", limit=2)
        assert hits[0][0].id == "kb://rate-limits#s0"
        assert hits[0][1] > 0.0

    def test_non_matching_query_scores_nothing(self) -> None:
        docs = [_doc("kb://billing#s0", "Refund policy and seats")]
        assert KeywordIndex(docs).search("kubernetes cluster autoscaling") == []

    def test_empty_query(self) -> None:
        docs = [_doc("kb://billing#s0", "Refund policy and seats")]
        assert KeywordIndex(docs).search("") == []
        assert KeywordIndex(docs).search("   !!!   ") == []

    def test_empty_corpus(self) -> None:
        assert KeywordIndex([]).search("anything") == []


# ── tokenize / heuristic_rerank / one_per_article ────────────────────────


class TestRerankHelpers:
    def test_tokenize_lowercases_and_keeps_hyphens(self) -> None:
        assert tokenize("HTTP 429, SSO log-in!") == ["http", "429", "sso", "log-in"]

    def test_category_match_boosts(self) -> None:
        billing = Evidence(id="kb://b#s0", title="B", source="kb://b#s0", snippet="x",
                           score=0.10, article_id="b", category="billing")
        other = Evidence(id="kb://a#s0", title="A", source="kb://a#s0", snippet="x",
                         score=0.12, article_id="a", category="login_issue")
        reranked = heuristic_rerank("billing", [other, billing])
        assert reranked[0].id == "kb://b#s0"
        assert reranked[0].score == pytest.approx(0.10 + 0.35)

    def test_title_overlap_boosts(self) -> None:
        mfa = Evidence(id="kb://m#s0", title="MFA recovery guide", source="kb://m#s0",
                       snippet="x", score=0.20, article_id="m")
        plain = Evidence(id="kb://p#s0", title="Plain notes", source="kb://p#s0",
                         snippet="x", score=0.20, article_id="p")
        reranked = heuristic_rerank("mfa recovery", [plain, mfa])
        assert reranked[0].id == "kb://m#s0"
        assert reranked[0].score > plain.score

    def test_empty_query_keeps_order_and_scores(self) -> None:
        a = Evidence(id="kb://a#s0", title="A", source="kb://a#s0", snippet="x",
                     score=0.5, article_id="a")
        assert heuristic_rerank("!!!", [a]) == [a]

    def test_one_per_article_keeps_best_and_order(self) -> None:
        a0 = Evidence(id="kb://a#s0", title="A", source="kb://a#s0", snippet="x",
                      score=0.9, article_id="a")
        b0 = Evidence(id="kb://b#s0", title="B", source="kb://b#s0", snippet="x",
                      score=0.5, article_id="b")
        a1 = Evidence(id="kb://a#s1", title="A", source="kb://a#s1", snippet="x",
                      score=0.4, article_id="a")
        kept = one_per_article([a0, b0, a1])
        assert [ev.id for ev in kept] == ["kb://a#s0", "kb://b#s0"]


# ── HybridRetriever ──────────────────────────────────────────────────────


class _FailingStore(InMemoryVectorStore):
    """A store whose semantic search raises (degradation test)."""

    def search(self, query_embedding: list[float], *, limit: int = 5) -> list[SearchHit]:
        raise RuntimeError("semantic path down")


class _NoKeywordStore(InMemoryVectorStore):
    """A store whose documents() raises on the keyword path's second call.

    The retriever takes one snapshot from ``documents()`` first, then the
    keyword path re-reads; raising on the second read simulates the keyword
    path failing while the store itself stays up.
    """

    def __init__(self, embeddings: FakeEmbeddings) -> None:
        super().__init__(embeddings)
        self._documents_calls = 0

    def documents(self) -> list[Document]:
        self._documents_calls += 1
        if self._documents_calls > 1:
            raise RuntimeError("keyword path down")
        return super().documents()


class TestHybridRetrieverModes:
    def test_in_memory_store_satisfies_protocol(self, emb: FakeEmbeddings) -> None:
        assert isinstance(InMemoryVectorStore(emb), DocumentStore)

    def test_hybrid_is_default_and_returns_evidence_shape(
        self, retriever: HybridRetriever
    ) -> None:
        evidence = retriever.retrieve("locked out after changing phones")
        assert evidence, "expected hits on the real KB"
        ev = evidence[0]
        assert isinstance(ev, Evidence)
        assert ev.id.startswith("kb://")
        assert ev.source.startswith("kb://") and "#" in ev.source
        assert ev.url.startswith("/knowledge/")
        assert ev.article_id and ev.title and ev.snippet
        assert 0.0 <= ev.score <= 1.0
        assert len(evidence) <= DEFAULT_LIMIT

    def test_one_hit_per_article(self, retriever: HybridRetriever) -> None:
        evidence = retriever.retrieve("login SSO problem", limit=5)
        articles = [ev.article_id for ev in evidence]
        assert len(articles) == len(set(articles))

    def test_keyword_mode_finds_exact_term(self, retriever: HybridRetriever) -> None:
        evidence = retriever.retrieve("HTTP 429 rate limit", mode=MODE_KEYWORD)
        assert evidence
        assert evidence[0].article_id == "api-rate-limits"

    def test_semantic_mode_uses_only_the_store(self, emb: FakeEmbeddings) -> None:
        docs = [
            _doc("kb://mfa-recovery#s0", "MFA recovery: locked out after changing phones, reset your second factor",
                 title="MFA recovery guide", category="login_issue"),
            _doc("kb://billing#s0", "Refund policy for seats and billing disputes",
                 title="Billing and refunds", category="billing"),
        ]
        store = InMemoryVectorStore(emb)
        store.add_documents(docs)
        hits = HybridRetriever(store, emb).retrieve_hits(
            "locked out changing phones", mode=MODE_SEMANTIC, limit=2
        )
        assert hits
        assert all(hit.in_semantic or not hit.in_keyword for hit in hits)
        # semantic-only: every returned hit came from the semantic list
        assert all(hit.in_semantic for hit in hits)

    def test_invalid_mode_raises(self, retriever: HybridRetriever) -> None:
        with pytest.raises(ValueError, match="unknown retrieval mode"):
            retriever.retrieve("anything", mode="fuzzy")

    def test_limit_respected(self, retriever: HybridRetriever) -> None:
        assert len(retriever.retrieve("login", limit=2)) <= 2


class TestHybridRetrieverDegradation:
    def test_semantic_failure_degrades_to_keyword(self, emb: FakeEmbeddings) -> None:
        docs = [_doc("kb://api-rate-limits#s0", "API returns HTTP 429 too many requests",
                     title="API rate limits", category="api_failure")]
        store = _FailingStore(emb)
        store.add_documents(docs)
        evidence = HybridRetriever(store, emb).retrieve("HTTP 429")
        assert [ev.article_id for ev in evidence] == ["api-rate-limits"]

    def test_keyword_failure_degrades_to_semantic(self, emb: FakeEmbeddings) -> None:
        docs = [_doc("kb://mfa-recovery#s0", "MFA recovery after changing phones",
                     title="MFA recovery guide", category="login_issue")]
        store = _NoKeywordStore(emb)
        store.add_documents(docs)
        evidence = HybridRetriever(store, emb).retrieve("changing phones mfa")
        assert evidence  # semantic path alone still answers
        assert all(ev.article_id == "mfa-recovery" for ev in evidence)

    def test_failing_reranker_keeps_results(self, retriever: HybridRetriever) -> None:
        def boom(query: str, candidates: list[Evidence]) -> list[Evidence]:
            raise RuntimeError("llm down")

        broken = HybridRetriever(retriever._store, retriever._embeddings, reranker=boom)
        evidence = broken.retrieve("locked out after changing phones")
        assert evidence  # degradation, not a crash

    def test_custom_reranker_reorders(self, emb: FakeEmbeddings) -> None:
        docs = [
            _doc("kb://a#s0", "alpha beta gamma", title="Alpha"),
            _doc("kb://b#s0", "alpha beta gamma", title="Beta"),
        ]
        store = InMemoryVectorStore(emb)
        store.add_documents(docs)

        def reverse(query: str, candidates: list[Evidence]) -> list[Evidence]:
            return list(reversed(candidates))

        retr = HybridRetriever(store, emb, reranker=reverse)
        evidence = retr.retrieve("alpha", limit=1)
        assert [ev.id for ev in evidence] == ["kb://b#s0"]

    def test_identity_reranker_is_passthrough(self) -> None:
        ev = Evidence(id="kb://a#s0", title="A", source="kb://a#s0", snippet="x",
                      score=0.1, article_id="a")
        assert identity_reranker("q", [ev]) == [ev]


# ── get_retriever factory ────────────────────────────────────────────────


class TestGetRetriever:
    def test_builds_from_settings(self) -> None:
        retr = get_retriever(_settings())
        assert isinstance(retr, HybridRetriever)


# ── End-to-end over the real KB (PLAN_PHASE Phase 5 exit criteria) ───────


class TestRealKbHitRate:
    """hit-rate@3 on the key demo queries — the Phase 5 exit measurement."""

    @pytest.mark.parametrize(
        ("query", "expected_article"),
        [
            ("locked out after changing phones MFA", "mfa-recovery"),
            ("SSO login fails for the whole team", "sso-saml-troubleshooting"),
            ("API returns HTTP 429 too many requests", "api-rate-limits"),
            ("refund charged for seats we do not use", "billing-invoices-faq"),
            ("uploads fail storage quota exceeded", "storage-quotas"),
            ("suspicious logins possible account breach", "security-incident-reporting"),
        ],
    )
    def test_expected_article_in_top_3(
        self, retriever: HybridRetriever, query: str, expected_article: str
    ) -> None:
        top = [ev.article_id for ev in retriever.retrieve(query, limit=3)]
        assert expected_article in top, f"expected {expected_article!r} in top 3, got {top}"

    def test_modes_agree_on_mfa_article(self, retriever: HybridRetriever) -> None:
        """PLAN_PHASE: the MFA query returns the expected article under every mode."""
        for mode in (MODE_HYBRID, MODE_KEYWORD):
            top = [ev.article_id for ev in retriever.retrieve("locked out after changing phones", mode=mode, limit=3)]
            assert "mfa-recovery" in top, f"mode {mode}: got {top}"

    def test_semantic_mode_hits_mfa_article(self, retriever: HybridRetriever) -> None:
        top = [ev.article_id for ev in retriever.retrieve("locked out after changing phones", mode=MODE_SEMANTIC, limit=5)]
        assert "mfa-recovery" in top

    def test_deterministic_across_runs(self, retriever: HybridRetriever) -> None:
        first = [ev.id for ev in retriever.retrieve("storage quota upload fails")]
        second = [ev.id for ev in retriever.retrieve("storage quota upload fails")]
        assert first == second

    def test_scores_are_fused_and_bounded(self, retriever: HybridRetriever) -> None:
        evidence = retriever.retrieve("login SSO problem", limit=5)
        scores = [ev.score for ev in evidence]
        assert scores == sorted(scores, reverse=True)
        assert all(0.0 < score < 1.0 for score in scores)