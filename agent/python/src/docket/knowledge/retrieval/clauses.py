"""Ask clauses: the separate requests inside one multi-part question, as extra search queries.

A question that asks two things ("What is the maximum payload of a control frame in RFC 6455, and what does RFC 7519
say about the exp claim?") is one long query to the lexical leg and one blurred vector to the semantic leg: the
passage for the second ask ranks below passages that only echo the whole sentence. Searching each ask by itself, and
fusing those lists with the whole-question list (`hybrid_search(extra_queries=...)`), lets a passage that answers
one ask win a slot. Deterministic text splitting only: no model, no new index, no change to how many passages are
returned. A question with a single ask yields no clauses, so its search is exactly what it was.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_ASK_WORD = r"(?:what|which|when|where|who|whom|whose|why|how|is|are|does|do|did|can|may|must|should|will)"
#: Boundaries between asks: a sentence end followed by an interrogative, "and/, and <interrogative>", "as well as".
_SPLIT = re.compile(
    rf"(?<=[?.!])\s+(?={_ASK_WORD}\b)|[,;]?\s+\band\s+(?={_ASK_WORD}\b)|[;,]\s+as well as\s+|\s+\bas well as\s+(?=what|which|when|where|who|how)",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z0-9][a-z0-9'.-]*", re.IGNORECASE)
_FILLER = frozenset("the a an of in on for to and or is are was were be been what which when where who whom whose why how "
                    "does do did can may must should will it its this that these those with by as at from i me my we our "
                    "you your say says said about when".split())
MIN_CONTENT_WORDS = 3
MAX_CLAUSES = 3


def _content_words(text: str) -> int:
    return sum(1 for w in _WORD.findall(text) if w.lower() not in _FILLER)


def ask_clauses(question: str) -> list[str]:
    """The asks of a multi-part question, each a standalone query; `[]` unless there are at least two real asks.
    A clause with fewer than `MIN_CONTENT_WORDS` content words ("what is excluded") is not an ask worth a search of
    its own and is dropped; with fewer than two usable clauses the question is treated as a single ask."""
    text = " ".join((question or "").split())
    if not text:
        return []
    parts = [p.strip(" ?.!,;") for p in _SPLIT.split(text) if p and p.strip(" ?.!,;")]
    asks = [p for p in parts if re.search(rf"\b{_ASK_WORD}\b", p, re.IGNORECASE) and _content_words(p) >= MIN_CONTENT_WORDS]
    # A leading statement of context ("I'm building a service ...") is not an ask; keep only parts that ask.
    unique = list(dict.fromkeys(asks))
    return unique[:MAX_CLAUSES] if len(unique) >= 2 else []


_SQUASH = re.compile(r"[^a-z0-9]+")
_STEM_SPLIT = re.compile(r"[\W_]+")
MIN_MARKER_CHARS = 4


def _squash(text: str) -> str:
    return _SQUASH.sub("", text.lower())


def document_markers(file_name: str, references: Sequence[str] = ()) -> set[str]:
    """Strings that identify one document inside a question: the references that resolved to it ("RFC 7519") and the
    words of its file name, all squashed to letters and digits ("rfc7519", "websocket")."""
    stem = file_name.rsplit(".", 1)[0] if "." in file_name else file_name
    words = [w for w in _STEM_SPLIT.split(stem.lower()) if len(w) >= MIN_MARKER_CHARS and not w.isdigit()]
    return {m for m in (*(_squash(r) for r in references), *words) if len(m) >= MIN_MARKER_CHARS}


def clauses_for_documents(clauses: Sequence[str], markers: Sequence[set[str]]) -> list[list[str]]:
    """The clauses to search inside each document (one list per document, in the given order). A clause that names one
    document belongs to that document only; a clause that names none is searched in every document; one that names
    several is searched in each of those. A marker shared by every document names none of them. Nothing here widens a
    search: it only decides which asks are searched where."""
    shared = set.intersection(*markers) if markers else set()
    own = [m - shared for m in markers]
    out: list[list[str]] = [[] for _ in markers]
    for clause in clauses:
        flat = _squash(clause)
        named = [i for i, m in enumerate(own) if any(x in flat for x in m)]
        for i in (named or range(len(markers))):
            out[i].append(clause)
    return out
