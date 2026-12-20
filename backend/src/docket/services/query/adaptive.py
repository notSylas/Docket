"""EXPERIMENTAL QUALIFICATION POLICY: when may answer generation run with thinking OFF?

Active only with `Settings.adaptive_thinking_enabled` (env DOCKET_ADAPTIVE_THINKING_ENABLED, default OFF). The
rules were frozen before any thinking-off generation (local-archive/accuracy-diagnosis-2026-12-04/closeout/
ELIGIBILITY_RULES.md). Pre-generation signals only: the question text, the route plan, the number of resolved
documents, the number of retrieved passages from that document, and whether conversation history exists. No model
call, no answer text, and NEVER the question's length. Anything else, or any uncertainty, keeps thinking ON.

Thinking is OFF only when ALL hold (reason code when it fails in brackets):

  1. The route is `identity` or `text`, there is no conversation history (history rewriting makes the question
     depend on prior turns), and exactly ONE document is resolved (named, resolved or selected scope).
     [route:<name>, history, no_plan, documents:<n>]
  2. Retrieval returned at least one passage from that document. [no_passages]
  3. One requested fact: at most one interrogative and no coordinated asks ("and what", "as well as", "in addition",
     a second question mark; "when/where" after another interrogative is a subordinate clause). [multiple_asks]
  4. No condition, exception or negation wording (word-boundary matches, n't contractions included): if, unless,
     except, excluding, otherwise, provided, only when, not, no, without, other than, in the event, fails to, has not,
     and similar: neither, nor, never, nothing, none, cannot, even if, whether, although, though, notwithstanding,
     subject to, save that, but. [condition:<word>]
  5. No comparison or synthesis wording: compare, versus, vs, difference between, both, each (except the fixed
     locative "on/in/at/upon each <noun>", e.g. "on each copy" -- the frozen pilot expects that question eligible),
     all of, summarize, explain why. [comparison:<word>]
  6. No numerical reasoning: sum, total, average, percent(age), per cent, "%", how many more/less/fewer/greater,
     calculate, compute, ratio, multiply, divide, subtract, combined, and "how many ... include/consist/contain"
     counts over passages. [numeric:<word>]
  7. A lookup-type fact: a definition, a stated value, a named item or list, or a yes/no. Needs a recognised lookup
     interrogative (what, which, who, whom, whose, when, where, how many/much/long/often/far, a leading auxiliary
     such as is/are/does, or an imperative list/name/state/identify/give) and none of why, bare "how", describe,
     discuss, analyse, evaluate, assess, implications, significance, overview. [not_lookup:<word>|not_lookup]

Quotation policy (same flag): one sentence is appended to the system prompt (`prompts.query.ADAPTIVE_QUOTE_NOTE`), and an answer's
double-quoted text of four or more words that does not occur verbatim (case, punctuation and whitespace normalised)
in the cited passages produces a validation WARNING only. It rewrites nothing and abstains on nothing, and a match
does not prove the claim is supported.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field

ELIGIBLE_ROUTES = ("identity", "text")
# Set by QueryService for one fast-path question; None = use the configured `answer_think`.
THINK_OVERRIDE: ContextVar[bool | None] = ContextVar("docket_think_override", default=None)


@dataclass(frozen=True)
class Decision:
    eligible: bool
    reasons: list[str] = field(default_factory=list)


def _norm(question: str) -> str:
    q = (question or "").lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", q).strip()


_CONDITION = re.compile(
    r"\b(if|unless|except|excluding|otherwise|provided|not|no|without|neither|nor|never|nothing|none|cannot|"
    r"whether|although|though|notwithstanding|but|"
    r"only when|other than|in the event|fails to|has not|even if|subject to|save that)\b|\w+n't\b"
)
_COMPARISON = re.compile(
    r"\b(compare|compared|comparing|comparison|versus|vs|difference between|differences between|both|all of|"
    r"summari[sz]e|summary|explain why)\b|(?<!\bon )(?<!\bin )(?<!\bat )(?<!\bupon )\beach\b"
)
_NUMERIC = re.compile(
    r"\b(sum|total|totals|average|mean value|percent|percentage|per cent|calculate|compute|ratio|multiply|divide|"
    r"subtract|combined|in total)\b|%|\bhow many (more|less|fewer|greater)\b"
)
_COUNT_OVER = re.compile(r"\bhow many\b.*\b(include|includes|including|consist|consists|contain|contains)\b")
_ASK = re.compile(
    r"\b(what|which|when|where|who|whom|whose|why|how (?:many|much|long|often|far)|how)\b"
)
_COORD = re.compile(
    r"\band (what|which|when|where|who|whom|whose|why|how|is|are|does|do|did|can|may|must|should|will)\b"
    r"|\bas well as\b|\bin addition\b|\balso (what|which|when|where|who|how)\b"
)
_NOT_LOOKUP = re.compile(
    r"\b(why|describe|discuss|analy[sz]e|evaluate|assess|implications?|significance|overview)\b"
)
_LOOKUP_ASK = re.compile(r"\b(what|which|when|where|who|whom|whose|how (?:many|much|long|often|far))\b")
_YES_NO = re.compile(r"\b(is|are|does|do|did|can|may|must|was|were|will|has|have|should)\b")
_IMPERATIVE = re.compile(r"\b(list|name|state|identify|give)\b")


def thinking_decision(
    question: str, *, route: str, n_documents: int, n_passages: int, has_history: bool,
) -> Decision:
    """Whether the answer may be generated with thinking off. See the module docstring for the rules."""
    reasons: list[str] = []
    if has_history:
        reasons.append("history")
    if route not in ELIGIBLE_ROUTES:
        reasons.append(f"route:{route or 'none'}")
    if n_documents != 1:
        reasons.append(f"documents:{n_documents}")
    elif n_passages < 1:
        reasons.append("no_passages")
    q = _norm(question)
    if not q:
        reasons.append("not_lookup")
        return Decision(False, reasons)
    found = _ASK.findall(q)
    # "when"/"where" after another interrogative is a subordinate clause ("what must you publish when conveying ...").
    asks = len([w for w in found if w not in ("when", "where")]) or len(found)
    if q.count("?") > 1 or asks > 1 or _COORD.search(q):
        reasons.append("multiple_asks")
    for m in _CONDITION.finditer(q):
        reasons.append(f"condition:{m.group(0)}")
        break
    m = _COMPARISON.search(q)
    if m:
        reasons.append(f"comparison:{m.group(0).strip()}")
    m = _NUMERIC.search(q) or _COUNT_OVER.search(q)
    if m:
        reasons.append(f"numeric:{m.group(0).strip()[:30]}")
    m = _NOT_LOOKUP.search(q)
    if m:
        reasons.append(f"not_lookup:{m.group(0)}")
    elif re.search(r"\bhow\b(?! (?:many|much|long|often|far))", q):
        reasons.append("not_lookup:how")
    elif not (_LOOKUP_ASK.search(q) or _YES_NO.search(q) or _IMPERATIVE.search(q)):
        reasons.append("not_lookup")
    return Decision(not reasons, reasons)


_QUANTITY_UNDER_CONDITION = re.compile(r"\bhow (?:many|much|long)\b.*\bif\b|\bif\b.*\bhow (?:many|much|long)\b")


def quantity_under_condition(question: str) -> bool:
    """"How many days can they take if they carry over the maximum?": a figure to be worked out under a stated supposition."""
    return bool(_QUANTITY_UNDER_CONDITION.search(_norm(question)))


def _flat(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower().replace("’", "'")).split())


_QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')


def unfound_quotes(answer: str, passages: Sequence[str], min_words: int = 4) -> list[str]:
    """Double-quoted spans of at least `min_words` words that occur in none of `passages` (normalised)."""
    flat = [_flat(p) for p in passages]
    out: list[str] = []
    for m in _QUOTED.finditer(answer or ""):
        span = m.group(1) or m.group(2) or ""
        norm = _flat(span)
        if len(norm.split()) >= min_words and not any(norm in p for p in flat):
            out.append(span.strip())
    return out


def quote_warning(answer: str, passages: Sequence[str]) -> str | None:
    missing = unfound_quotes(answer, passages)
    return "quoted text not found in the cited passages: " + "; ".join(f'"{s}"' for s in missing) if missing else None
