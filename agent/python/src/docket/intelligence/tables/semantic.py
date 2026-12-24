"""Hybrid semantic ranking of already-valid table programs (research module DIR-03; no generative model).

Pangu's lesson (discriminate among enumerated candidates instead of generating one) and the Qwen3-Reranker idea (score the
relevance of a candidate description to the query) are used with the ONLY embedding component the repo has: an injected
``embedder`` with ``embed_batch(list[str]) -> list[list[float]]``.

What it does: for the few lexically best, distinct programs that survived every hard rejection, a short description is built
*from the program itself* (never from the question), one batched embed call scores ``[question] + descriptions``, and the
cosine similarities are turned into a bounded z-score that is added to the lexical score.

What it cannot do (enforced by the caller, `candidates.select`): rescue a program below the lexical floor, resurrect a
rejected program, add programs, or run when the request is unresolved. Everything here is pure; failures raise and the
caller falls back to the lexical ranking.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from typing import Any, Protocol

K = 8               # programs scored semantically (top lexical, distinct programs, after every hard constraint)
W_SEM = 1.5         # weight of the z-scored cosine added to the lexical score
Z_CLIP = 2.0        # z is clipped to [-Z_CLIP, Z_CLIP]
SEM_WINDOW = 1.5    # only programs within this lexical distance (2x the ambiguity margin) of the best may be re-ordered
_EPS = 1e-9


class Embedder(Protocol):
    def embed_batch(self, texts: list[str]) -> list[list[float]]: ...


def descriptor(candidate: Any) -> str:
    """A plain-text description of what the program reads, built only from the program and the table it runs on."""
    facts = candidate.facts or {}
    features = candidate.features
    parts = [f"operation: {features.get('operation', '')}".strip()]
    if facts.get("measure"):
        parts.append("measure: " + "; ".join(facts["measure"]))
    if facts.get("rows"):
        parts.append("row: " + "; ".join(facts["rows"]))
    if facts.get("periods"):
        parts.append("period: " + "; ".join(facts["periods"]))
    if features.get("units"):
        parts.append("unit: " + ", ".join(features["units"]))
    if features.get("qualifiers"):
        parts.append("qualifier: " + ", ".join(q.replace("_", " ") for q in features["qualifiers"]))
    if facts.get("table"):
        parts.append("table: " + "; ".join(t for t in facts["table"] if t))
    return ". ".join(parts)


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    if na < _EPS or nb < _EPS:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def score_pool(question: str, pool: Sequence[Any], embedder: Embedder) -> dict:
    """One batched embed call; raises on any malformed answer. Returns per-candidate cosines, z and the blended addend."""
    texts = [question, *(descriptor(c) for c in pool)]
    vectors = embedder.embed_batch(texts)
    if len(vectors) != len(texts) or len({len(v) for v in vectors}) != 1 or not vectors[0] \
            or not all(math.isfinite(x) for v in vectors for x in v):
        raise ValueError("the embedder returned a malformed batch")
    cosines = [_cosine(vectors[0], v) for v in vectors[1:]]
    mean = statistics.fmean(cosines)
    spread = statistics.pstdev(cosines)
    z = [max(-Z_CLIP, min(Z_CLIP, (c - mean) / (spread + _EPS))) if spread > _EPS else 0.0 for c in cosines]
    return {"cosines": cosines, "z": z, "added": [W_SEM * v for v in z], "descriptors": texts[1:], "embed_calls": 1}
