"""Bounded multi-step retrieval for multi-hop questions (fixed pipeline, not the agent loop).

After the first retrieval, decide cheaply whether the question looks like a
chain ("the performer of X", "the person who founded Y") or names an entity no
retrieved passage mentions. If so, build at most `max_rounds` follow-up search
queries -- deterministically from the question's own entities and the bridge
entities in the top passages, optionally led by one short LLM sub-query -- run
them, and append at most `max_extra` new chunks. Everything added was retrieved
by the normal hybrid search, so every citation still refers to a real chunk.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

logger = logging.getLogger(__name__)

_QUESTION_WORDS = {
    "what", "who", "whom", "whose", "when", "where", "which", "why", "how", "in", "on", "at", "is",
    "are", "was", "were", "did", "does", "do", "the", "a", "an", "of", "for", "to", "from", "by",
    "with", "and", "or", "if", "as", "that", "this", "these", "those", "it", "its", "his", "her",
    "their", "he", "she", "they", "there", "section", "article", "clause", "table", "figure",
    "page", "total", "year", "name", "can", "could", "would", "should", "will", "has", "have", "had",
    "be", "been", "not", "but", "after", "before", "during", "under", "than", "then", "i", "we",
}
_CONNECTORS = {"of", "the", "de", "la", "le", "von", "van", "and", "&", "for", "in", "on", "du", "del"}
_WORD = r"[A-Z][\w'’\-\.]*"
_ENTITY_RE = re.compile(
    rf"({_WORD}(?:\s+(?:(?:of|the|de|la|le|von|van|du|del|and|&|for|in|on)\s+)*{_WORD})*)"
)
_QUOTED_RE = re.compile(r"[\"“‘']([^\"”’']{3,80})[\"”’']")

# Relative-clause / possessive-chain patterns typical of multi-hop questions.
_CHAIN_RES = [
    re.compile(r"\b(?:of|by|for|from|in|to)\s+the\s+[\w\- ]{1,40}?\s+(?:who|that|which|whose|where)\b", re.I),
    re.compile(r"\bwho\b.{1,80}\bthe\b.{1,60}\b(?:of|by)\b", re.I),
    re.compile(r"\bthe\s+\w+(?:\s+\w+)?\s+of\s+the\s+\w+(?:\s+\w+)?\s+of\b", re.I),
    re.compile(r"\b(?:whose|where\s+\w+\s+was\s+(?:born|founded|located|headquartered))\b", re.I),
    re.compile(
        r"\b(?:performer|author|creator|founder|director|spouse|mother|father|husband|wife|producer|"
        r"composer|writer|owner|ceo|president|capital|leader|head|member|developer|publisher|child|"
        r"son|daughter|sibling|brother|sister|inventor|architect|designer|manufacturer|governor|mayor|"
        r"singer|artist|label|league|predecessor|successor|parent|subsidiary)s?\s+of\b", re.I),
    re.compile(r"\bthe\s+(?:\w+\s+){1,3}(?:that|which|who)\s+\w+\s+(?:the|a|an)\b", re.I),
]


def extract_entities(text: str) -> list[str]:
    """Capitalised spans and quoted titles, in order, de-duplicated. Single
    sentence-initial question words and stopwords are dropped."""
    found: list[str] = []
    for m in _QUOTED_RE.finditer(text):
        found.append(m.group(1).strip())
    for m in _ENTITY_RE.finditer(text):
        span = m.group(1).strip(" .,'’-")
        words = span.split()
        while words and words[0].lower() in _QUESTION_WORDS:
            words.pop(0)
        while words and words[-1].lower() in _CONNECTORS:
            words.pop()
        if not words:
            continue
        span = " ".join(words)
        if len(words) == 1 and (len(span) < 3 or span.lower() in _QUESTION_WORDS):
            continue
        found.append(span)
    seen: set[str] = set()
    out: list[str] = []
    for e in found:
        k = e.lower()
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def looks_chained(question: str) -> bool:
    return any(r.search(question) for r in _CHAIN_RES)


def missing_entities(question: str, texts: list[str]) -> list[str]:
    hay = "\n".join(texts).lower()
    return [e for e in extract_entities(question) if e.lower() not in hay]


def should_run(question: str, texts: list[str]) -> bool:
    """Cheap gate: a chain-shaped question, or a named entity absent from the
    first-pass evidence. Plain single-hop questions return False."""
    return looks_chained(question) or bool(missing_entities(question, texts))


def _residual(question: str) -> str:
    """The question with its named entities removed (what is being asked)."""
    q = question
    for e in sorted(extract_entities(question), key=len, reverse=True):
        q = re.sub(re.escape(e), " ", q, flags=re.I)
    words = [w for w in re.findall(r"[\w'\-]+", q) if w.lower() not in _QUESTION_WORDS]
    return " ".join(words[:8])


def bridge_entities(question: str, texts: list[str], limit: int = 2) -> list[str]:
    """Entities in the top passages that the question does not name, ranked by
    how often they occur (ties: first seen)."""
    qlow = question.lower()
    counts: dict[str, int] = {}
    order: dict[str, int] = {}
    for t in texts:
        for e in extract_entities(t):
            k = e.lower()
            if k in qlow or len(e) < 4 or len(e.split()) > 6:
                continue
            counts[e] = counts.get(e, 0) + 1
            order.setdefault(e, len(order))
    ranked = sorted(counts, key=lambda e: (-counts[e], order[e]))
    return ranked[:limit]


SUBQUERY_SYSTEM = (
    "You help search a document collection. Given a question and the passages found so far, write ONE "
    "short search query (under 12 words) for the missing fact needed next to answer the question "
    "(for example the entity a passage mentions, plus the property asked about). "
    "If the passages already contain everything, reply NONE. Reply with the query only."
)


def llm_subquery(gateway: Any, question: str, texts: list[str], *, model: str | None = None) -> str | None:
    snippets = "\n---\n".join(t[:300] for t in texts[:3])
    try:
        opts: dict[str, Any] = {"options": {"temperature": 0, "num_predict": 48}, "think": False}
        if model:
            opts["model"] = model
        out = gateway.generate(
            system=SUBQUERY_SYSTEM,
            prompt=f"Question: {question}\n\nPassages found so far:\n{snippets}\n\nNext search query:",
            **opts,
        )
    except Exception:  # noqa: BLE001 - best effort
        logger.warning("multistep sub-query call failed", exc_info=True)
        return None
    q = out.strip().splitlines()[0].strip().strip("\"'") if out.strip() else ""
    if not q or q.upper().startswith("NONE") or len(q) > 200:
        return None
    return q


def plan_queries(
    question: str,
    texts: list[str],
    *,
    gateway: Any | None = None,
    use_llm: bool = False,
    max_rounds: int = 2,
    llm_model: str | None = None,
) -> list[str]:
    """Follow-up search queries (at most `max_rounds`, distinct, none equal to the question)."""
    queries: list[str] = []
    if use_llm and gateway is not None:
        q = llm_subquery(gateway, question, texts[:3], model=llm_model)
        if q:
            queries.append(q)
    resid = _residual(question)
    for e in missing_entities(question, texts):
        queries.append(f"{e} {resid}".strip())
    for e in bridge_entities(question, texts[:3]):
        queries.append(f"{e} {resid}".strip())
    out: list[str] = []
    seen = {question.strip().lower()}
    for q in queries:
        k = q.strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(q)
        if len(out) >= max_rounds:
            break
    return out


def extend(
    question: str,
    resolved: list,
    search: Callable[[str], list],
    *,
    gateway: Any | None = None,
    use_llm: bool = False,
    max_rounds: int = 2,
    max_extra: int = 6,
    llm_model: str | None = None,
) -> tuple[list, dict]:
    """Return (resolved + new chunks appended, info). `search(query)` returns
    resolved chunks for that query. Never raises."""
    info: dict = {"ran": False, "queries": [], "added": 0}
    try:
        texts = [r.text for r in resolved]
        if not should_run(question, texts):
            return resolved, info
        info["ran"] = True
        have = {r.chunk_id for r in resolved}
        extra: list = []
        for q in plan_queries(question, texts, gateway=gateway, use_llm=use_llm,
                              max_rounds=max_rounds, llm_model=llm_model):
            info["queries"].append(q)
            for c in search(q):
                if c.chunk_id not in have and len(extra) < max_extra:
                    have.add(c.chunk_id)
                    extra.append(c)
        info["added"] = len(extra)
        return list(resolved) + extra, info
    except Exception:  # noqa: BLE001
        logger.warning("multistep retrieval failed; continuing without it", exc_info=True)
        return resolved, info
