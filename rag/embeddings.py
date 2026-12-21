"""Embedding provider — Phase 5, P5-2 (CLAUDE.md §8).

Turns a chunk's text into a fixed-length fingerprint (vector) so it can be
found by *meaning*, not keywords.  The project ships one provider:

``FakeEmbeddings`` — a **hashed bag-of-words**: every word is hashed with
BLAKE2b (stable across machines and Python runs, unlike :func:`hash`) into
one of ``EMBEDDING_DIMENSIONS`` buckets; counts are then L2-normalised so
cosine similarity between vectors is well defined.

Guarantees the rest of the pipeline relies on:

- **Deterministic**: same text ⇒ same vector, on every machine and every run.
  Reindexing (P5-4) therefore replaces chunks instead of churning vectors.
- **Offline**: no API key, no network, no model download (F14).
- **Fixed dimension**: the vector length equals ``EMBEDDING_DIMENSIONS``,
  which must match the vector store's collection dimension
  (``InMemoryVectorStore`` checks this at construction, not at query time).

A real provider (e.g. OpenAI embeddings) plugs in behind the same
:class:`Embeddings` protocol; the factory :func:`get_embeddings` reads
``Settings.EMBEDDING_PROVIDER`` and fails loudly for unknown values — the
config error surfaces at startup, not at query time (Phase 5 infra rule).
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol, runtime_checkable

from backend.app.core.config import Settings, get_settings

#: Word tokens: letters (any script), digits, and the intra-word marks the
#: knowledge base uses ("HTTP 429", "4xx", "e-mail", "MFA-2").
_TOKEN_RE = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)

#: Default fingerprint size, matching ``EMBEDDING_DIMENSIONS`` / .env.example.
DEFAULT_DIMENSIONS = 384


@runtime_checkable
class Embeddings(Protocol):
    """What every embedding provider must offer.

    Implementations must be deterministic: identical text produces an
    identical list of floats, forever.
    """

    dimensions: int

    def embed_text(self, text: str) -> list[float]:
        """Embed one text into a ``dimensions``-long vector."""
        ...

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch; same result as calling :meth:`embed_text` per item."""
        ...


class FakeEmbeddings:
    """Deterministic hashed bag-of-words embeddings (offline, F14).

    Each word is hashed into one of ``dimensions`` buckets (hash collisions
    act like a coarse semantic tie — good enough for a fake provider).  The
    bag of counts is L2-normalised, so dot product == cosine similarity.
    """

    def __init__(self, dimensions: int = DEFAULT_DIMENSIONS) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self.dimensions = dimensions

    def embed_text(self, text: str) -> list[float]:
        """Hash every token into the vector, then L2-normalise it.

        Repeated tokens count more (a chunk about "MFA" several times leans
        towards the "MFA" bucket).  Empty/whitespace text maps to the all-zero
        vector — the store keeps it but similarity against anything is 0.
        """
        counts = [0.0] * self.dimensions
        for token in _TOKEN_RE.finditer(text):
            digest = hashlib.blake2b(
                token.group(0).lower().encode("utf-8"), digest_size=8
            ).digest()
            bucket = int.from_bytes(digest, "big") % self.dimensions
            counts[bucket] += 1.0
        norm = math.sqrt(sum(c * c for c in counts))
        if norm == 0.0:
            return [0.0] * self.dimensions
        return [c / norm for c in counts]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts (order preserved)."""
        return [self.embed_text(t) for t in texts]


def get_embeddings(settings: Settings | None = None) -> Embeddings:
    """Return the configured embedding provider.

    ``fake`` (the default, offline) returns :class:`FakeEmbeddings` sized by
    ``EMBEDDING_DIMENSIONS``.  Any other provider raises :class:`ValueError`
    naming the provider — no real provider exists yet (Phase 5 scope is the
    offline pipeline); the error is the startup-time config failure the
    infra design asks for, instead of a silent fallback.
    """
    settings = settings or get_settings()
    provider = settings.EMBEDDING_PROVIDER.strip().lower()
    if provider == "fake":
        return FakeEmbeddings(settings.EMBEDDING_DIMENSIONS)
    msg = (
        f"unknown EMBEDDING_PROVIDER: {settings.EMBEDDING_PROVIDER!r} "
        "(only 'fake' is implemented in this phase)"
    )
    raise ValueError(msg)


__all__ = [
    "DEFAULT_DIMENSIONS",
    "Embeddings",
    "FakeEmbeddings",
    "get_embeddings",
]