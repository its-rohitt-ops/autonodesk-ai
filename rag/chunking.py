"""Heading-aware chunking — Phase 5, P5-1 (CLAUDE.md §8).

Every chunk is **heading-split, then 900-char windows with 150-char overlap**,
and prefixed with ``"{title} - {heading}"`` so short chunks stay retrievable:
the prefix gives a tiny chunk the article's context, and because the prefix is
applied *after* windowing, every window of a long section keeps the identity
prefix too (a bare middle window would otherwise lose it).

Pure and deterministic: same input ⇒ same chunk ids, on every machine. That
matters because P5-2 stores chunks by id and P5-4 reindexes them.

Steps (:func:`chunk_article`):

1. Split the body at ``##``/``###`` heading lines; text before the first
   heading belongs to an implicit ``""`` section.
2. Window each section's raw body into ≤ ``CHUNK_SIZE`` pieces with
   ``CHUNK_SIZE - CHUNK_OVERLAP`` stride.
3. Prefix every piece with ``"{title} - {heading}"`` (skipped when the piece
   already begins with the heading, so a short section is not doubled).
4. Build ids as ``kb://<slug>#s<index>`` — stable, unique, and the same
   shape as the evidence ``source`` field (``kb://slug#section``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Window size in characters (CLAUDE.md §8: 900-char windows …).
CHUNK_SIZE = 900
#: Overlap between consecutive windows (… with 150-char overlap).
CHUNK_OVERLAP = 150

#: ``##`` or ``###`` heading lines (a leading ``#`` title heading is kept
#: inside the implicit first section and skipped as a break).
_HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class KBChunk:
    """One retrievable chunk of a knowledge-base article.

    ``text`` is what gets embedded and shown as an evidence snippet. ``id``
    is stable across runs (``kb://<slug>#s<n>``) so reindexing replaces
    chunks instead of duplicating them.
    """

    id: str
    article_id: str
    title: str
    heading: str
    text: str
    category: str | None = None
    tags: tuple[str, ...] = ()

    def evidence_source(self) -> str:
        """The evidence ``source`` for this chunk: ``kb://<slug>#s<n>``."""
        return self.id


def chunk_article(
    slug: str,
    title: str,
    body: str,
    *,
    category: str | None = None,
    tags: tuple[str, ...] = (),
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[KBChunk]:
    """Split one article into heading-aware, prefixed chunks.

    ``chunk_size``/``overlap`` default to the project's 900/150 but are
    parameters so tests can exercise the windowing on tiny inputs.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must satisfy 0 <= overlap < chunk_size")

    chunks: list[KBChunk] = []
    index = 0
    for heading, section_body in _split_sections(body):
        section_body = section_body.strip()
        if not section_body:
            continue
        prefix = _prefixed_head(title, heading, section_body)
        # Window the raw body so the 900/150 contract holds on content, then
        # prefix every window so each chunk is self-contained.
        budget = max(chunk_size - len(prefix) - 1, 1) if prefix else chunk_size
        for window in _windows(section_body, budget, overlap):
            text = f"{prefix}\n{window}" if prefix else window
            chunks.append(
                KBChunk(
                    id=f"kb://{slug}#s{index}",
                    article_id=slug,
                    title=title,
                    heading=heading,
                    text=text,
                    category=category,
                    tags=tags,
                )
            )
            index += 1
    return chunks


def _split_sections(body: str) -> list[tuple[str, str]]:
    """Split the body at heading lines into ``(heading, section_body)`` pairs.

    Text before the first recognised heading forms the implicit ``""``
    section. A ``#`` title heading is not matched by :data:`_HEADING_RE`, so
    it stays inside that first section.
    """
    sections: list[tuple[str, str]] = []
    last = 0
    current_heading = ""
    for match in _HEADING_RE.finditer(body):
        sections.append((current_heading, body[last : match.start()]))
        current_heading = match.group(2).strip()
        last = match.end()
    sections.append((current_heading, body[last:]))
    return sections


def _prefixed_head(title: str, heading: str, section_body: str) -> str:
    """Return the ``"{title} - {heading}"`` prefix line, or ``""``.

    Skipped when the section already starts with its heading line, so the
    heading is not stated twice in the same chunk.
    """
    if not heading:
        return ""
    first_line = section_body.splitlines()[0].lstrip("#").strip() if section_body else ""
    if first_line == heading:
        return ""
    return f"{title} - {heading}"


def _windows(text: str, size: int, overlap: int) -> list[str]:
    """Slide a ``size``-wide window with ``overlap`` chars of overlap.

    Whole chunks (``len(text) <= size``) pass through unchanged. Windows are
    trimmed of leading/trailing whitespace but never re-joined, so the overlap
    guarantee holds on the raw characters.
    """
    if len(text) <= size:
        return [text]
    stride = size - overlap
    length = len(text)
    windows: list[str] = []
    start = 0
    while True:
        piece = text[start : start + size].strip()
        if piece:
            windows.append(piece)
        if start + size >= length:  # this window reaches the end; stop
            break
        start += stride
    return windows


__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "KBChunk",
    "chunk_article",
]