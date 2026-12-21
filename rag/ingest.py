"""Chunking + ingest command — Phase 5.

P5-1 lands the chunker and a **dry-run** ingest report: read the knowledge
base, chunk every article, print the article and chunk counts. P5-2 adds the
``--index`` mode: embed every chunk with the configured provider and upsert
the fingerprints into the configured vector store (P5-4 makes that the
default and adds the admin reindex route).

Usage::

    python -m rag.ingest                        # dry run: load + chunk + report
    python -m rag.ingest --index                # dry run + index into the store
    python -m rag.ingest --data-dir custom/path

Exit code 0 on success, 1 on a missing/broken knowledge base or a bad
store/embedding configuration — so CI and the Makefile can rely on it.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from rag.chunking import KBChunk, chunk_article
from rag.embeddings import Embeddings, get_embeddings
from rag.loaders import KBArticle, load_article_files
from rag.vector_store import Document, VectorStoreService, get_vector_store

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


def chunk_to_document(chunk: KBChunk, embedding: list[float]) -> Document:
    """One chunk + its fingerprint → an indexable :class:`Document`.

    The metadata carries everything the P5-3 retriever needs to cite and
    filter a hit without another lookup.
    """
    return Document(
        id=chunk.id,
        text=chunk.text,
        embedding=embedding,
        metadata={
            "article_id": chunk.article_id,
            "title": chunk.title,
            "heading": chunk.heading,
            "category": chunk.category,
            "tags": list(chunk.tags),
            "source": chunk.evidence_source(),
        },
    )


def index_chunks(
    chunks: list[KBChunk],
    store: VectorStoreService,
    embeddings: Embeddings,
) -> int:
    """Embed every chunk and upsert it into ``store``; returns store size.

    Stable ids mean reindexing replaces chunks instead of duplicating them.
    """
    documents = [chunk_to_document(chunk, embeddings.embed_text(chunk.text)) for chunk in chunks]
    return store.add_documents(documents)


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
    """CLI entry point for ``make ingest`` (dry run; ``--index`` indexes)."""
    parser = argparse.ArgumentParser(
        prog="python -m rag.ingest",
        description="Chunk the CloudDesk knowledge base (P5-1 dry run, P5-2 --index).",
    )
    parser.add_argument(
        "--data-dir",
        default=DEFAULT_DATA_DIR,
        help=f"sample-data directory containing knowledge_base/ (default: {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "--index",
        action="store_true",
        help="also embed and upsert the chunks into the configured vector store",
    )
    args = parser.parse_args(argv)

    try:
        article_count, chunks = ingest_dry_run(Path(args.data_dir))
        if args.index:
            store = get_vector_store()
            embeddings = get_embeddings()
            total = index_chunks(chunks, store, embeddings)
            print(f"indexed: {total} documents in the {store.__class__.__name__}")
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    return 0 if article_count > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())