"""Shadow-mode claim verification of a finished query result.

Called after the final answer exists. It reads the answer and the passages it
cited, and returns a plain dict of verdicts for a side channel; it never
returns, changes or suppresses anything that reaches the user, and it never
raises: any failure (including a failing verifier or resolver) yields None.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import Any

from docket.intelligence.verification.models import EvidenceItem, Verdict
from docket.intelligence.verification.semantic import (
    LlmSemanticVerifier,
    SemanticResult,
    SemanticVerifier,
)
from docket.intelligence.verification.verifier import verify_answer

logger = logging.getLogger(__name__)


class _Deadline:
    """Stops asking the model once a wall-clock budget is spent."""

    def __init__(self, inner: SemanticVerifier, seconds: float):
        self._inner, self._until = inner, time.monotonic() + seconds

    def verify(self, claim, evidence: Sequence[EvidenceItem]) -> SemanticResult:
        if time.monotonic() >= self._until:
            return SemanticResult(Verdict.INSUFFICIENT, reason="verification time budget used up")
        return self._inner.verify(claim, evidence)


def shadow_verify(
    *,
    answer: str,
    abstained: bool,
    cited: Sequence[tuple[str, str]],
    resolver: Any,
    table_record: dict | None = None,
    gateway: Any | None = None,
    semantic: bool = False,
    model: str | None = None,
    budget_s: float = 30.0,
    semantic_verifier: SemanticVerifier | None = None,
    seed: int | None = None,
) -> dict[str, Any] | None:
    """``cited`` is ``(citation_label, chunk_id)`` for each final citation.
    Returns ``AnswerVerification.to_record()`` or None on any failure."""
    try:
        if abstained or not (answer or "").strip():
            return None
        ids = list(dict.fromkeys(chunk_id for _, chunk_id in cited))
        resolved = resolver.resolve_many(ids) if ids else []
        if len(resolved) != len(ids):
            return None
        by_id = dict(zip(ids, resolved, strict=True))
        evidence = [
            EvidenceItem(label, chunk_id, by_id[chunk_id].source_display_name, by_id[chunk_id].text)
            for label, chunk_id in cited if chunk_id in by_id
        ]
        verifier = semantic_verifier
        if verifier is None and semantic and gateway is not None:
            verifier = LlmSemanticVerifier(gateway, model=model, seed=seed)
        if verifier is not None:
            verifier = _Deadline(verifier, budget_s)
        record = verify_answer(answer, evidence, calculation=table_record, semantic=verifier).to_record()
        record["mode"] = "shadow"
        return record
    except Exception:
        logger.warning("claim verification failed; answer unchanged", exc_info=True)
        return None
