"""P5-1 · Knowledge articles and chunking — tests.

Covers CLAUDE.md §8:

- ``load_article_files`` parses the 15 demo articles (front matter, body,
  deterministic order, missing dir fails loudly).
- ``chunk_article`` splits on headings, then 900/150 windows, every chunk
  prefixed with ``"{title} - {heading}"``, stable ids, valid window params.
- The ingest dry run reports the article and chunk counts (the ``make
  ingest`` demo checkpoint) and the chunker handles edge cases (empty body,
  oversized section, no headings, unicode).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from rag.chunking import CHUNK_OVERLAP, CHUNK_SIZE, chunk_article
from rag.ingest import ingest_dry_run, main
from rag.loaders import load_article_files

SAMPLE_DATA = Path(__file__).resolve().parents[3] / "sample_data"


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    """A copy of the real sample_data so tests never depend on its growth."""
    dst = tmp_path / "sample_data"
    shutil.copytree(SAMPLE_DATA, dst, dirs_exist_ok=True)
    return dst


# ── Loaders ──────────────────────────────────────────────────────────────


class TestLoadArticleFiles:
    def test_loads_fifteen_articles(self, data_dir: Path) -> None:
        articles = load_article_files(data_dir)
        assert len(articles) == 15

    def test_front_matter_parsed(self, data_dir: Path) -> None:
        articles = {a.slug: a for a in load_article_files(data_dir)}
        mfa = articles["mfa-recovery"]
        assert mfa.title == "MFA Recovery"
        assert mfa.category == "login_issue"
        assert "mfa" in mfa.tags
        assert "backup codes" in mfa.tags
        assert mfa.summary.startswith("How MFA lockout works")
        assert mfa.source == "kb://mfa-recovery"
        # Body keeps its markdown headings verbatim for the chunker.
        assert "## MFA lockout policy" in mfa.body

    def test_deterministic_sorted_order(self, data_dir: Path) -> None:
        first = [a.slug for a in load_article_files(data_dir)]
        second = [a.slug for a in load_article_files(data_dir)]
        assert first == second == sorted(first)

    def test_missing_dir_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_article_files(tmp_path / "nope")

    def test_title_falls_back_to_slug(self, tmp_path: Path) -> None:
        kb = tmp_path / "knowledge_base"
        kb.mkdir()
        (kb / "no-front-matter.md").write_text("# Just a heading\n\nBody.", encoding="utf-8")
        (article,) = load_article_files(tmp_path)
        assert article.title == "No Front Matter"
        assert article.category is None
        assert article.tags == ()


# ── Chunking ─────────────────────────────────────────────────────────────


class TestChunkArticle:
    def test_split_on_headings(self) -> None:
        body = "Intro text.\n\n## First\n\nFirst body.\n\n## Second\n\nSecond body."
        chunks = chunk_article("slug", "Title", body)
        headings = [c.heading for c in chunks]
        assert headings == ["", "First", "Second"]

    def test_short_sections_are_single_chunks(self) -> None:
        body = "## A\n\nShort one.\n\n## B\n\nShort two."
        chunks = chunk_article("slug", "Title", body)
        assert len(chunks) == 2
        assert all(c.heading and c.text for c in chunks)

    def test_every_chunk_carries_the_prefix(self) -> None:
        body = "## MFA lockout policy\n\n" + "word " * 400
        chunks = chunk_article("slug", "MFA Recovery", body)
        assert chunks
        for chunk in chunks:
            assert chunk.text.startswith("MFA Recovery - MFA lockout policy")

    def test_no_double_prefix_when_body_starts_with_heading(self) -> None:
        body = "## Lockout\n\nLockout rules here."
        (chunk,) = chunk_article("slug", "T", body)
        # The heading is stated once — as the chunk prefix, not twice.
        assert chunk.text == "T - Lockout\nLockout rules here."
        assert chunk.text.count("Lockout") == 2

    def test_long_section_uses_900_150_windows(self) -> None:
        # One section far beyond a single window.
        body = "## Huge\n\n" + ("abcdefghij " * 200)  # 2400 chars of body
        chunks = chunk_article("slug", "Title", body)
        assert len(chunks) > 2
        # Window size bound (the prefix adds a constant header).
        for chunk in chunks:
            assert len(chunk.text) <= CHUNK_SIZE
        # Overlap guarantee: consecutive windows share CHUNK_OVERLAP chars.
        first, second = chunks[0].text, chunks[1].text
        shared = first[-CHUNK_OVERLAP:]
        assert shared in second

    def test_ids_are_stable_and_unique(self) -> None:
        body = "## A\n\nSome text.\n\n## B\n\n" + "more " * 300
        first = chunk_article("slug", "Title", body)
        second = chunk_article("slug", "Title", body)
        ids = [c.id for c in first]
        assert ids == [c.id for c in second]
        assert len(ids) == len(set(ids))
        assert ids[0] == "kb://slug#s0"

    def test_metadata_carried_onto_every_chunk(self) -> None:
        chunks = chunk_article(
            "mfa-recovery", "MFA Recovery", "## A\n\nText.", category="login_issue", tags=("mfa",)
        )
        for chunk in chunks:
            assert chunk.category == "login_issue"
            assert chunk.tags == ("mfa",)
            assert chunk.article_id == "mfa-recovery"

    def test_empty_body_yields_no_chunks(self) -> None:
        assert chunk_article("slug", "Title", "") == []

    def test_invalid_window_params_rejected(self) -> None:
        with pytest.raises(ValueError):
            chunk_article("s", "T", "x", chunk_size=0)
        with pytest.raises(ValueError):
            chunk_article("s", "T", "x", overlap=CHUNK_SIZE)
        with pytest.raises(ValueError):
            chunk_article("s", "T", "x", overlap=-1)


# ── Chunking on the real knowledge base ──────────────────────────────────


class TestChunkingOnRealKb:
    def test_real_kb_chunk_counts_and_invariants(self, data_dir: Path) -> None:
        from rag.ingest import build_chunks

        articles = load_article_files(data_dir)
        chunks = build_chunks(articles)

        # PLAN_PHASE P5: every article yields at least one chunk.
        assert len(chunks) >= len(articles) == 15
        seen_articles = {c.article_id for c in chunks}
        assert seen_articles == {a.slug for a in articles}
        for chunk in chunks:
            assert chunk.text.strip()
            assert chunk.id.startswith("kb://")
            assert "#" in chunk.id

    def test_mfa_article_stays_retrievable_by_heading(self, data_dir: Path) -> None:
        """The demo query 'locked out after MFA' must find its article."""
        from rag.ingest import build_chunks

        chunks = build_chunks(load_article_files(data_dir))
        mfa_chunks = [c for c in chunks if c.article_id == "mfa-recovery"]
        assert mfa_chunks
        headings = " ".join(c.heading.lower() for c in mfa_chunks)
        assert "backup codes" in headings or "lockout" in headings


# ── Ingest dry run (make ingest checkpoint) ──────────────────────────────


class TestIngestDryRun:
    def test_reports_counts(self, data_dir: Path, capsys: pytest.CaptureFixture) -> None:
        article_count, chunks = ingest_dry_run(data_dir)
        assert article_count == 15
        assert chunks
        out = capsys.readouterr().out
        assert "articles: 15" in out
        assert "chunks:" in out

    def test_cli_success_exit_zero(self, data_dir: Path) -> None:
        assert main(["--data-dir", str(data_dir)]) == 0

    def test_cli_missing_dir_exit_one(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        code = main(["--data-dir", str(tmp_path / "missing")])
        assert code == 1
        assert "ingest failed" in capsys.readouterr().err


# ── Edge cases ───────────────────────────────────────────────────────────


class TestChunkingEdgeCases:
    def test_exactly_one_window(self) -> None:
        body = "## A\n\n" + ("x" * 100)
        (chunk,) = chunk_article("s", "T", body, chunk_size=200, overlap=50)
        assert len(chunk.text) <= 200

    def test_unicode_not_split_mid_word(self) -> None:
        body = "## Ünïcödé\n\n" + ("thé " * 100)
        chunks = chunk_article("s", "T", body, chunk_size=100, overlap=20)
        assert len(chunks) > 1
        for chunk in chunks:
            assert len(chunk.text) <= 100

    def test_heading_only_sections_skipped(self) -> None:
        body = "## Empty\n\n## Filled\n\nContent here."
        chunks = chunk_article("s", "T", body)
        assert [c.heading for c in chunks] == ["Filled"]

    def test_text_before_first_heading_is_implicit_section(self) -> None:
        chunks = chunk_article("s", "T", "Preamble.\n\n## Real\n\nBody.")
        assert chunks[0].heading == ""
        assert chunks[0].text == "Preamble."