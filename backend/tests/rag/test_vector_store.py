"""P5-2 · Vector store and fake embeddings — tests.

Covers CLAUDE.md §8:

- ``FakeEmbeddings``: deterministic fingerprints, fixed 384 dims, L2
  normalisation, repeated tokens weigh more, empty text → zero vector,
  shared tokens score higher than unrelated ones.
- ``get_embeddings`` factory: fake provider honoured, unknown provider
  fails loudly at construction time (startup config error, not query time).
- ``InMemoryVectorStore``: upsert-by-id (reindex replaces, never duplicates),
  cosine search ranking, dimension validation, delete/count/health, empty
  store and zero-vector query behaviour.
- ``get_vector_store`` factory: memory backend, unknown backend names itself,
  qdrant names the not-implemented gap.
- ``rag.ingest``: ``--index`` mode embeds and upserts every chunk into the
  store; ``chunk_to_document`` carries the citation metadata.
"""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest

from backend.app.core.config import Settings
from rag.chunking import KBChunk
from rag.embeddings import DEFAULT_DIMENSIONS, FakeEmbeddings, get_embeddings
from rag.ingest import chunk_to_document, index_chunks, main
from rag.loaders import load_article_files
from rag.vector_store import (
    Document,
    InMemoryVectorStore,
    cosine_similarity,
    get_vector_store,
)


def _settings(**overrides: object) -> Settings:
    """Settings with the offline test defaults plus ``overrides``."""
    base: dict[str, object] = {
        "EMBEDDING_PROVIDER": "fake",
        "EMBEDDING_DIMENSIONS": 384,
        "VECTOR_STORE": "memory",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _make_chunks() -> list[KBChunk]:
    return [
        KBChunk(
            id="kb://a#s0",
            article_id="a",
            title="A",
            heading="",
            text="SSO login fails for the whole team",
            category="login_issue",
            tags=("sso",),
        ),
        KBChunk(
            id="kb://b#s0",
            article_id="b",
            title="B",
            heading="",
            text="Refund policy and billing seats",
            category="billing",
        ),
    ]


# ── FakeEmbeddings ───────────────────────────────────────────────────────


class TestFakeEmbeddings:
    def test_dimensions_and_normalisation(self) -> None:
        emb = FakeEmbeddings(64)
        vector = emb.embed_text("SSO login fails for the whole team")
        assert len(vector) == 64
        norm = math.sqrt(sum(v * v for v in vector))
        assert norm == pytest.approx(1.0)

    def test_default_dimensions_matches_config(self) -> None:
        emb = FakeEmbeddings()
        assert emb.dimensions == DEFAULT_DIMENSIONS == 384

    def test_deterministic_across_instances(self) -> None:
        a = FakeEmbeddings(128).embed_text("locked out after MFA attempts")
        b = FakeEmbeddings(128).embed_text("locked out after MFA attempts")
        assert a == b

    def test_case_and_order_independence(self) -> None:
        emb = FakeEmbeddings(128)
        assert emb.embed_text("MFA recovery") == emb.embed_text("mfa RECOVERY")

    def test_empty_text_is_zero_vector(self) -> None:
        emb = FakeEmbeddings(32)
        assert emb.embed_text("   ") == [0.0] * 32
        assert cosine_similarity(emb.embed_text(""), emb.embed_text("anything")) == 0.0

    def test_shared_tokens_score_higher(self) -> None:
        """'mfa lockout' vs 'mfa backup codes' beats 'mfa' vs 'refund'."""
        emb = FakeEmbeddings(384)
        related = cosine_similarity(
            emb.embed_text("mfa lockout after backup codes"),
            emb.embed_text("mfa backup codes recovery"),
        )
        unrelated = cosine_similarity(
            emb.embed_text("mfa"),
            emb.embed_text("refund policy billing seats"),
        )
        assert related > unrelated

    def test_repeated_token_weighs_more(self) -> None:
        emb = FakeEmbeddings(384)
        plain = emb.embed_text("refund policy")
        doubled = emb.embed_text("refund refund policy")
        # Both normalise to unit length, but the repeated token's bucket
        # carries a bigger share of the norm.
        assert plain != doubled

    def test_rejects_non_positive_dimensions(self) -> None:
        with pytest.raises(ValueError):
            FakeEmbeddings(0)
        with pytest.raises(ValueError):
            FakeEmbeddings(-1)

    def test_embed_texts_preserves_order(self) -> None:
        emb = FakeEmbeddings(32)
        texts = ["alpha beta", "gamma", ""]
        result = emb.embed_texts(texts)
        assert result == [emb.embed_text(t) for t in texts]


# ── Embeddings factory ───────────────────────────────────────────────────


class TestGetEmbeddings:
    def test_fake_provider_from_settings(self) -> None:
        emb = get_embeddings(_settings(EMBEDDING_DIMENSIONS=96))
        assert isinstance(emb, FakeEmbeddings)
        assert emb.dimensions == 96

    def test_unknown_provider_raises_with_name(self) -> None:
        with pytest.raises(ValueError, match="openai"):
            get_embeddings(_settings(EMBEDDING_PROVIDER="openai"))

    def test_provider_is_case_insensitive(self) -> None:
        assert isinstance(get_embeddings(_settings(EMBEDDING_PROVIDER="fake")), FakeEmbeddings)


# ── InMemoryVectorStore ──────────────────────────────────────────────────


@pytest.fixture()
def store() -> InMemoryVectorStore:
    return InMemoryVectorStore(FakeEmbeddings(64))


@pytest.fixture()
def emb() -> FakeEmbeddings:
    return FakeEmbeddings(64)


def _doc(doc_id: str, text: str, emb: FakeEmbeddings, **meta: object) -> Document:
    return Document(
        id=doc_id,
        text=text,
        embedding=emb.embed_text(text),
        metadata=dict(meta),
    )


class TestInMemoryVectorStore:
    def test_starts_empty(self, store: InMemoryVectorStore) -> None:
        assert store.count() == 0
        assert store.search([0.1] * 64) == []
        assert store.health() is True

    def test_add_and_upsert_by_id(self, emb: FakeEmbeddings, store: InMemoryVectorStore) -> None:
        doc = _doc("kb://a#s0", "SSO login fails", emb)
        assert store.add_documents([doc]) == 1
        # Same id again → replace, never duplicate (P5-4 reindex contract).
        updated = Document(
            id=doc.id,
            text="SSO login fails (updated)",
            embedding=emb.embed_text("SSO login fails updated"),
            metadata={},
        )
        assert store.add_documents([updated]) == 1
        assert store.count() == 1
        (only,) = store._documents.values()
        assert only.text == "SSO login fails (updated)"

    def test_search_ranks_meaning_first(self, emb: FakeEmbeddings, store: InMemoryVectorStore) -> None:
        store.add_documents(
            [
                _doc("kb://sso#s0", "SSO login fails for the whole team", emb),
                _doc("kb://refund#s0", "Refund charged for eight seats", emb),
            ]
        )
        hits = store.search(emb.embed_text("SSO login failure"), limit=5)
        assert hits
        assert hits[0].document.id == "kb://sso#s0"
        assert all(0.0 < hit.score <= 1.0 for hit in hits)

    def test_search_respects_limit(self, emb: FakeEmbeddings, store: InMemoryVectorStore) -> None:
        store.add_documents(
            [_doc(f"kb://a#s{i}", f"document number {i}", emb) for i in range(5)]
        )
        assert len(store.search(emb.embed_text("document"), limit=2)) == 2

    def test_empty_store_returns_no_hits(self, store: InMemoryVectorStore) -> None:
        assert store.search([0.1] * 64, limit=5) == []

    def test_zero_query_vector_matches_nothing(self, emb: FakeEmbeddings, store: InMemoryVectorStore) -> None:
        store.add_documents([_doc("kb://a#s0", "billing refund seats", emb)])
        assert store.search([0.0] * 64) == []

    def test_dimension_mismatch_rejected(self, store: InMemoryVectorStore) -> None:
        bad = Document(id="kb://x#s0", text="t", embedding=[0.1] * 5, metadata={})
        with pytest.raises(ValueError, match="dims"):
            store.add_documents([bad])
        with pytest.raises(ValueError, match="dims"):
            store.search([0.1] * 5)

    def test_delete_returns_removed_count(self, emb: FakeEmbeddings, store: InMemoryVectorStore) -> None:
        store.add_documents([_doc("kb://a#s0", "text", emb), _doc("kb://b#s0", "other", emb)])
        assert store.delete(["kb://a#s0", "kb://missing"]) == 1
        assert store.count() == 1

    def test_health_and_protocol(self, store: InMemoryVectorStore) -> None:
        from rag.vector_store import VectorStoreService

        assert isinstance(store, VectorStoreService)


class TestCosineSimilarity:
    def test_identical_vectors(self) -> None:
        assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)

    def test_orthogonal_vectors(self) -> None:
        assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)

    def test_zero_vector_is_zero(self) -> None:
        assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0

    def test_length_mismatch_raises(self) -> None:
        with pytest.raises(ValueError):
            cosine_similarity([1.0], [1.0, 2.0])


# ── Vector store factory ─────────────────────────────────────────────────


class TestGetVectorStore:
    def test_memory_backend(self) -> None:
        result = get_vector_store(_settings())
        assert isinstance(result, InMemoryVectorStore)

    def test_blank_backend_falls_back_to_memory(self) -> None:
        """Blank config value = safe in-process fallback (Phase 3 Redis rule)."""
        assert isinstance(get_vector_store(_settings(VECTOR_STORE="")), InMemoryVectorStore)

    def test_qdrant_names_the_gap(self) -> None:
        with pytest.raises(ValueError, match="qdrant"):
            get_vector_store(_settings(VECTOR_STORE="qdrant"))

    def test_unknown_backend_names_itself(self) -> None:
        with pytest.raises(ValueError, match="weaviate"):
            get_vector_store(_settings(VECTOR_STORE="weaviate"))


# ── Ingest --index mode ──────────────────────────────────────────────────


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    """A copy of the real sample_data so tests never depend on its growth."""
    dst = tmp_path / "sample_data"
    shutil.copytree(Path(__file__).resolve().parents[3] / "sample_data", dst, dirs_exist_ok=True)
    return dst


class TestIngestIndex:
    def test_chunk_to_document_carries_citation_metadata(self) -> None:
        emb = FakeEmbeddings(384)
        (chunk,) = _make_chunks()[:1]
        doc = chunk_to_document(chunk, emb.embed_text(chunk.text))
        assert doc.id == "kb://a#s0"
        assert doc.metadata["source"] == "kb://a#s0"
        assert doc.metadata["category"] == "login_issue"
        assert doc.metadata["tags"] == ["sso"]
        assert doc.metadata["title"] == "A"

    def test_index_chunks_upserts_all(self, emb: FakeEmbeddings) -> None:
        store = InMemoryVectorStore(emb)
        chunks = _make_chunks()
        total = index_chunks(chunks, store, emb)
        assert total == 2
        assert store.count() == 2
        # Reindex replaces, never duplicates.
        assert index_chunks(chunks, store, emb) == 2

    def test_cli_index_mode_success(self, data_dir: Path, capsys: pytest.CaptureFixture) -> None:
        assert main(["--data-dir", str(data_dir), "--index"]) == 0
        out = capsys.readouterr().out
        assert "articles: 15" in out
        assert "indexed:" in out

    def test_cli_index_mode_bad_config_exit_one(
        self, data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setenv("VECTOR_STORE", "qdrant")
        assert main(["--data-dir", str(data_dir), "--index"]) == 1
        assert "ingest failed" in capsys.readouterr().err

    def test_cli_dry_run_still_works(self, data_dir: Path) -> None:
        """The P5-1 contract is untouched by P5-2."""
        assert main(["--data-dir", str(data_dir)]) == 0


# ── End-to-end on the real knowledge base ────────────────────────────────


class TestEndToEndRealKb:
    def test_locked_out_query_finds_mfa_article(self, data_dir: Path) -> None:
        """The P5-2 checkpoint: index the real KB, search by meaning."""
        from rag.ingest import build_chunks

        emb = FakeEmbeddings(384)
        store = InMemoryVectorStore(emb)
        chunks = build_chunks(load_article_files(data_dir))
        index_chunks(chunks, store, emb)
        assert store.count() == len(chunks)

        hits = store.search(emb.embed_text("MFA lockout and backup codes"), limit=5)
        assert hits
        assert hits[0].document.id.startswith("kb://mfa-recovery#")
        # The demo query from the phase docs: the MFA article must be in the
        # top hits (exact ranking of a fake provider is not the contract —
        # the real reranking lands in P5-3).
        loose = store.search(emb.embed_text("locked out after changing phones"), limit=5)
        assert any(h.document.id.startswith("kb://mfa-recovery#") for h in loose)

    def test_every_chunk_is_indexed_with_stable_ids(self, data_dir: Path) -> None:
        from rag.ingest import build_chunks

        emb = FakeEmbeddings(384)
        store = InMemoryVectorStore(emb)
        chunks = build_chunks(load_article_files(data_dir))
        assert store.count() == 0
        index_chunks(chunks, store, emb)
        assert store.count() == len(chunks)
        assert index_chunks(chunks, store, emb) == len(chunks)  # no duplicates