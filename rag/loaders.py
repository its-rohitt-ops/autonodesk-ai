"""Knowledge-article loading — Phase 5, P5-1 (CLAUDE.md §8).

The pipeline starts at ``sample_data/knowledge_base/*.md``. Each file carries
a small YAML front-matter block (``title``, ``category``, ``tags``, ``summary``)
followed by a markdown body. :func:`load_article_files` turns those files into
:class:`KBArticle` records that the chunker consumes.

Design notes:

- The parser is self-contained: it reuses the same ``---`` front-matter format
  as ``backend/app/services/seed_service.py`` (which writes the same articles
  into the ``support_articles`` table) but does not import it. The RAG layer
  "must not know about tickets" (CLAUDE.md §4.2) and stays usable from the
  ``make ingest`` command without a database.
- Articles are sorted by file name so ingest order — and therefore chunk ids —
  is deterministic across machines.
- The markdown body is kept verbatim (headings intact); splitting happens in
  :mod:`rag.chunking`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class KBArticle:
    """One parsed knowledge-base article.

    ``slug`` is the file stem (``mfa-recovery``); ``source`` is the evidence
    base used later by the retriever (``kb://<slug>``).
    """

    slug: str
    title: str
    body: str
    category: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)
    summary: str = ""

    @property
    def source(self) -> str:
        """Evidence source prefix for this article (``kb://<slug>``)."""
        return f"kb://{self.slug}"


def load_article_files(data_dir: Path) -> list[KBArticle]:
    """Parse every ``*.md`` article under ``data_dir/knowledge_base``.

    Files are processed in sorted (slug) order for deterministic ingest.
    Raises :class:`FileNotFoundError` when the directory is missing — a broken
    demo install should fail loudly, like the seed loader.
    """
    kb_dir = Path(data_dir) / "knowledge_base"
    if not kb_dir.is_dir():
        raise FileNotFoundError(f"knowledge base directory not found: {kb_dir}")

    articles: list[KBArticle] = []
    for path in sorted(kb_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        meta, body = _split_front_matter(text)
        slug = path.stem
        title = str(meta.get("title") or slug.replace("-", " ").title())
        summary = str(meta.get("summary") or "").strip()
        # Keep the summary inside the body as well, so a short article whose
        # summary is its most quotable sentence stays retrievable.
        if summary and summary not in body:
            body = f"{summary}\n\n{body}"
        tags = meta.get("tags")
        articles.append(
            KBArticle(
                slug=slug,
                title=title,
                body=body.strip(),
                category=str(meta["category"]) if meta.get("category") else None,
                tags=tuple(str(t) for t in tags) if isinstance(tags, list) else (),
                summary=summary,
            )
        )
    return articles


def _split_front_matter(text: str) -> tuple[dict[str, object], str]:
    """Split a leading ``--- … ---`` block from the markdown body.

    Mirrors ``seed_service._split_front_matter``: YAML when available, a small
    ``key: value`` / ``key: [a, b]`` fallback otherwise. The body keeps its
    leading headings untouched.
    """
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    head = text[3:end]
    body = text[end + 4 :].lstrip("\n")
    try:
        import yaml  # type: ignore[import-not-found]

        meta = yaml.safe_load(head)
        if isinstance(meta, dict):
            return meta, body
    except ImportError:
        pass
    return _parse_simple_front_matter(head), body


def _parse_simple_front_matter(head: str) -> dict[str, object]:
    """Minimal ``key: value`` / ``key: [a, b]`` front-matter parser (no deps)."""
    meta: dict[str, object] = {}
    for raw_line in head.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = _parse_scalar(value.strip())
    return meta


def _parse_scalar(value: str) -> object:
    """Parse a simple YAML scalar: quoted string, inline list, or bare string."""
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item.strip()) for item in inner.split(",")]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


__all__ = ["KBArticle", "load_article_files"]