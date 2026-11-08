"""Second-stage reranker over the fused candidate pool (Upgrade doc 05 section 7).

Pointwise yes/no relevance scoring with a local Ollama model (experiment E4):
the score is logsumexp(logprob of "yes" variants) - logsumexp(logprob of "no"
variants) on the first generated token. Scores only REORDER already-retrieved
candidates; nothing is added, so every citation still refers to a retrieved
chunk. Any error, timeout or malformed reply falls back to the RRF order.
"""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Callable, Sequence

logger = logging.getLogger(__name__)

RERANK_SYSTEM = (
    "You judge search results. Given a question and a passage from a document, answer 'yes' if the passage "
    "contains the specific information (the exact figure, cell, row, name or fact) needed to answer the "
    "question, otherwise answer 'no'. Reply with exactly one word: yes or no."
)

# (question, passage) -> score (higher = more relevant). May raise.
Scorer = Callable[[str, str], float]


def _logsumexp(xs: Sequence[float]) -> float:
    if not xs:
        return -50.0
    m = max(xs)
    return m + math.log(sum(math.exp(x - m) for x in xs))


def passage_text(chunk) -> str:
    parts = [getattr(chunk, "location", None) or "", *(getattr(chunk, "context", None) or []), chunk.text]
    return "\n".join(p for p in parts if p)


def ollama_scorer(model: str, *, num_ctx: int = 8192, max_chars: int = 6000) -> Scorer:
    """Build the production scorer (one /api/chat call per passage, 1 token)."""
    import ollama

    client = ollama.Client()

    def score(question: str, passage: str) -> float:
        resp = client.chat(
            model=model,
            think=False,
            logprobs=True,
            top_logprobs=20,
            options={"temperature": 0, "num_predict": 1, "num_ctx": num_ctx},
            messages=[
                {"role": "system", "content": RERANK_SYSTEM},
                {
                    "role": "user",
                    "content": f"Question: {question}\n\nPassage:\n{passage[:max_chars]}\n\n"
                    "Does the passage contain what is needed to answer the question? yes or no:",
                },
            ],
        )
        tops = resp["logprobs"][0]["top_logprobs"]
        yes = [t["logprob"] for t in tops if t["token"].strip().lower() == "yes"]
        no = [t["logprob"] for t in tops if t["token"].strip().lower() == "no"]
        if not yes and not no:
            raise ValueError("reranker reply had neither yes nor no in top logprobs")
        return _logsumexp(yes) - _logsumexp(no)

    return score


def rerank(
    question: str,
    candidates: list,
    scorer: Scorer,
    *,
    top_k: int,
    workers: int = 4,
    timeout_s: float = 30.0,
) -> tuple[list, dict]:
    """Return (`candidates` reordered best-first and cut to `top_k`, info).

    `candidates` are objects with `.text` (resolved evidence) in RRF order. On
    any failure the original order cut to `top_k` is returned, info["fallback"]
    names the reason. Ties keep RRF order (stable sort)."""
    info: dict = {"n": len(candidates), "fallback": None, "seconds": 0.0}
    base = candidates[:top_k]
    if len(candidates) <= 1:
        return base, info
    t0 = time.perf_counter()
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        futures = [pool.submit(scorer, question, passage_text(c)) for c in candidates]
        deadline = t0 + timeout_s
        scores = [f.result(timeout=max(0.0, deadline - time.perf_counter())) for f in futures]
    except FutureTimeout:
        info["fallback"] = "timeout"
        return base, info
    except Exception as exc:  # noqa: BLE001 - reranking is best-effort
        logger.warning("rerank failed (%s); keeping RRF order", exc)
        info["fallback"] = f"error: {exc}"
        return base, info
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        info["seconds"] = time.perf_counter() - t0
    order = sorted(range(len(candidates)), key=lambda i: -scores[i])
    info["scores"] = [round(s, 3) for s in scores]
    return [candidates[i] for i in order[:top_k]], info
