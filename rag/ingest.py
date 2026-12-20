"""Chunking + ingest-count command — Phase 5.

P5-1 lands the chunker and a **dry-run** ingest report: read the knowledge
base, chunk every article, print the article and chunk counts. This is the
"``make ingest`` reports the article and chunk counts" demo checkpoint,
minus the vector store (P5-2) which is where the chunks get indexed.

Usage::

    python -m rag.ingest            # from the repo root (PYTHONPATH=".")
    python -m rag.ingest --data-dir custom/path

Exit code 0 on success, 1 on a missing/broken knowledge base — so CI and the
Makefile can rely on it.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from rag.chunking import KBChunk, chunk_article
from rag.loaders import KBArticle, load_article_files

#: Default sample-data directory (Settings.SAMPLE_DATA_DIR).
DEFAULT_DATA_DIR = "sample_data"


def build_chunks(articles: list[KBArticle]) -> list[KBChunk]:
    """Chunk every article in order; article ids keep ingest order stable."""
    chunks: list[KBChunk] = []
    for article in articles:
        chunks.extend(
            chunk_article(
                article.slug,
                article.title,
                article.body,
                category=article.category,
                tags=article.tags,
            )
        )
    return chunks


def ingest_dry_run(data_dir: Path, *, verbose: bool = True) -> tuple[int, list[KBChunk]]:
    """Load, chunk, and report. Returns ``(article_count, chunks)``.

    With ``verbose`` prints one line per article and a totals line — the
    ``make ingest`` output.
    """
    articles = load_article_files(data_dir)
    chunks = build_chunks(articles)

    if verbose:
        print(f"knowledge base: {data_dir / 'knowledge_base'}")
        per_article = Counter(c.article_id for c in chunks)
        for article in articles:
            print(f"  {article.slug:32s} {per_article[article.slug]:2d} chunks")
        print(f"articles: {len(articles)}  chunks: {len(chunks)}")
    return len(articles), chunks


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``make ingest`` (P5-1 dry run; P5-4 adds indexing)."""
    parser = argparse.ArgumentParser(
        prog="python -m rag.ingest",
        description="Chunk the CloudDesk knowledge base (P5-1 dry run).",
    )
    parser.add_argument(
        "--data-dir",
        default=DEFAULT_DATA_DIR,
        help=f"sample-data directory containing knowledge_base/ (default: {DEFAULT_DATA_DIR})",
    )
    args = parser.parse_args(argv)

    try:
        article_count, _ = ingest_dry_run(Path(args.data_dir))
    except (FileNotFoundError, OSError) as exc:
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    return 0 if article_count > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())