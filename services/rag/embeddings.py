"""Deterministic 384-dim offline text embeddings for policy and decision retrieval."""

from __future__ import annotations

import hashlib
import math
import re

EMBEDDING_DIM = 384
TOKEN_RE = re.compile(r"[a-z0-9_.-]+")

STOPWORDS = frozenset(
    {
        "the",
        "is",
        "are",
        "was",
        "were",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "as",
        "at",
        "it",
        "this",
        "that",
        "what",
        "why",
        "how",
        "when",
        "where",
        "who",
        "which",
        "do",
        "does",
        "did",
        "be",
        "been",
        "can",
        "could",
        "would",
        "should",
    }
)


def _add_feature(vec: list[float], feature: str, weight: float) -> None:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    idx = int.from_bytes(digest[:4], "little") % EMBEDDING_DIM
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    vec[idx] += sign * weight


def embed_text(text: str) -> list[float]:
    """Produce an L2-normalized 384-dimensional vector using unigram, bigram, and char-trigram hashing."""
    vec = [0.0] * EMBEDDING_DIM
    tokens = [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]
    if not tokens:
        tokens = TOKEN_RE.findall(text.lower())

    for tok in tokens:
        _add_feature(vec, f"w:{tok}", 2.0)
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                _add_feature(vec, f"c:{tok[i:i+3]}", 0.5)

    for i in range(len(tokens) - 1):
        _add_feature(vec, f"b:{tokens[i]}_{tokens[i+1]}", 1.5)

    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        return vec
    return [round(v / norm, 6) for v in vec]
