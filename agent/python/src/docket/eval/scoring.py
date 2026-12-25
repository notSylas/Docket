"""Deterministic scoring of recorded runs against gold questions.

Everything here is pure (no I/O, no model calls). Where a regex cannot decide
whether an answer is right (paraphrased facts, whether a cited chunk really
supports a claim) the result is `Verdict.NEEDS_JUDGE`; the LLM judge that
resolves those lands in a later task and plugs into `undecidable_by_regex`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from docket.eval.schema import REGEX_PREFIX, Question, RunRecord
from docket.intelligence.outcome import is_answered
from docket.intelligence.query.citations import CITATION_TAG_RE as _CITATION_TAG_RE
from docket.intelligence.query.prompts import ABSTENTION_PHRASE

# Ollama drops the *start* of an over-long prompt, so a prompt_eval_count far
# below the size we sent means truncation. ~4 chars/token is the rough English
# ratio; the 0.7 slack keeps table-heavy text (fewer chars/token) from tripping it.
CHARS_PER_TOKEN = 4.0
TRUNCATION_RATIO = 0.7

_DASHES = "‐‑‒–—―−"
_DASH_RE = re.compile(f"[{_DASHES}]")
_QUOTE_TABLE = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_WS_RE = re.compile(r"\s+")
_DIGIT_RE = re.compile(r"\d")


def normalize_text(text: str) -> str:
    """Case/whitespace/thousands-separator/unicode-dash normalization.

    NFKC folds non-breaking spaces and full-width forms; en/em/minus dashes
    become '-'; curly quotes become straight; "1,200" becomes "1200"; runs of
    whitespace collapse to one space.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _DASH_RE.sub("-", text).translate(_QUOTE_TABLE)
    text = _THOUSANDS_RE.sub("", text)
    return _WS_RE.sub(" ", text).strip().casefold()


def strip_citations(answer: str) -> str:
    """Remove `[file #chunk]` tags so a tag can never satisfy a content match."""
    return _CITATION_TAG_RE.sub(" ", answer)


_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen").split()
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
# "one" and "zero" are left alone: they are more often pronouns or prose than figures.
_WORD_NUMBER_RE = re.compile(
    rf"\b(?:({'|'.join(_TENS)})(?:[- ]({'|'.join(_UNITS[1:10])}))?|({'|'.join(_UNITS[2:])}))\b")
_SCALES = {"hundred": 10**2, "thousand": 10**3, "lakh": 10**5, "million": 10**6, "crore": 10**7, "billion": 10**9}
_SCALED_RE = re.compile(rf"(?<![\w.])(\d+(?:\.\d+)?) ?({'|'.join(_SCALES)})\b")
# A math or unit expression may be spaced differently by different renderers; ordinary words may not.
_SPACING_FREE_RE = re.compile(r"[=+*/^<>∠×÷°]|\d ?- ?\d")
_LABEL_RE = re.compile(r"\b[A-Z]{2,5}\b")
_OTHER_FORM_RE = re.compile(
    rf"\b(?:one|zero|half|quarter|dozen|score|{'|'.join(_SCALES)}|bn|mn|fortnight|week|month|year|day|hour|minute)s?\b")


def canonical_numbers(text: str) -> str:
    """Normalized text with number words and scale words written as digits ("six" -> "6", "3.4 million" -> "3400000")."""
    def word(m: re.Match) -> str:
        return str(_TENS[m[1]] + (_UNITS.index(m[2]) if m[2] else 0)) if m[1] else str(_UNITS.index(m[3]))

    def scaled(m: re.Match) -> str:
        value = Decimal(m[1]) * _SCALES[m[2]]
        return str(int(value)) if value == value.to_integral_value() else str(value)

    return _SCALED_RE.sub(scaled, _WORD_NUMBER_RE.sub(word, text))


def _bounded(pattern: str) -> str:
    """Regex for a plain pattern as whole figures and words: "5" is not in "25" or "5.5", "six" not in "sixteen"."""
    # A figure and its unit may be written with or without a space ("5 gbp", "5gbp").
    parts = re.split(r"(?<=\d) ?(?=[^\W\d_])|(?<=[^\W\d_]) ?(?=\d)", pattern)
    body = r" ?".join(re.escape(p) for p in parts)
    first, last = pattern[0], pattern[-1]
    head = r"(?<!\d)(?<!\d\.)" if first.isdigit() else r"(?<![^\W\d_])" if first.isalpha() else ""
    tail = r"(?!\d|\.\d)" if last.isdigit() else r"(?=(?:e?s)?(?![^\W\d_]))" if last.isalpha() else ""
    return head + body + tail


def matches(pattern: str, normalized_text: str) -> bool:
    """`pattern` is plain text (normalized, whole figures and words) or `re:<regex>`
    (searched, case-insensitively, in already-normalized text)."""
    if pattern.startswith(REGEX_PREFIX):
        return re.search(pattern[len(REGEX_PREFIX) :], normalized_text, re.IGNORECASE) is not None
    normalized_pattern = normalize_text(pattern)
    if not normalized_pattern:
        return False
    for wanted, text in ((normalized_pattern, normalized_text),
                         (canonical_numbers(normalized_pattern), canonical_numbers(normalized_text))):
        if re.search(_bounded(wanted), text):
            return True
    # Equations and symbols are spaced differently by different renderers ("V = I R" vs "V = IR",
    # "10⁻⁷" NFKC-folds to "10-7"). Only such expressions are compared with all whitespace removed.
    # So are upper-case labels ("angle BCA" / "angle B C A").
    if not (_SPACING_FREE_RE.search(normalized_pattern) or _LABEL_RE.search(pattern)):
        return False
    wanted = _WS_RE.sub("", normalized_pattern)
    head = r"(?<!\d)" if wanted[0].isdigit() else ""
    tail = r"(?!\d|\.\d)" if wanted[-1].isdigit() else ""
    return re.search(head + re.escape(wanted) + tail, _WS_RE.sub("", normalized_text)) is not None


def _prepare_answer(answer: str) -> str:
    return normalize_text(strip_citations(answer))


@dataclass(frozen=True)
class ContainsCheck:
    found: list[str]
    missing: list[str]

    @property
    def ok(self) -> bool:
        return not self.missing


def check_must_contain(answer: str, patterns: list[str]) -> ContainsCheck:
    text = _prepare_answer(answer)
    found = [p for p in patterns if matches(p, text)]
    return ContainsCheck(found=found, missing=[p for p in patterns if p not in found])


def check_must_not_contain(answer: str, patterns: list[str]) -> list[str]:
    """The forbidden patterns that DO appear in the answer (empty = clean)."""
    text = _prepare_answer(answer)
    return [p for p in patterns if matches(p, text)]


# -- abstention ------------------------------------------------------------


def is_abstention(answer: str) -> bool:
    """True iff the answer is exactly the fixed refusal phrase (ignoring case,
    whitespace, and any citation tags). A refusal with extra content is NOT an
    abstention -- the plan requires "exactly abstains"."""
    return normalize_text(strip_citations(answer)) == normalize_text(ABSTENTION_PHRASE)


def record_abstained(record: RunRecord) -> bool:
    """Structured status first (`answer_status == "ABSTAINED"`), the exact
    fixed phrase as fallback so records without the field score as before."""
    if record.answer_outcome is not None and not is_answered(record.answer_outcome):
        return True  # INT-05: a refusal, a question back, or a failure was not an answer, whatever its text says
    return record.answer_status == "ABSTAINED" or is_abstention(record.answer)


def contains_refusal(answer: str) -> bool:
    """True if the refusal phrase appears anywhere (a hedged, partial refusal)."""
    return normalize_text(ABSTENTION_PHRASE) in normalize_text(answer)


_ABSENCE_RE = re.compile(
    r"\b(?:contains?|has|have|includes?|specif(?:y|ies)|addresses|provides?|states?|mentions?)\s+no\b"
    r"|\bdoes\s+not\s+(?:contain|include|specify|address|provide|mention|state|have|set\s+out)\b"
    r"|\bno\s+(?:such\s+)?[\w\s-]{0,40}?(?:clause|provision|information|requirement|term)\b"
    r"|\bnot\s+(?:found|present)\b"
)
_HEDGE_RE = re.compile(r"\b(?:however|but|although|except|unless|typically|generally|usually)\b")


def _doc_basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _strip_doc_names(text: str) -> str:
    """Drop file-name-like tokens (they carry digits that are not answer values)."""
    return " ".join(t for t in text.split() if "_" not in t and not re.search(r"\.\w{2,4}$", t))


def is_cited_absence(question: Question, record: RunRecord) -> bool:
    """A cited "the named document contains no such provision" answer to an unanswerable
    question about a named document. Deterministic: the answer must (1) not be the abstention
    sentence, (2) state absence plainly, (3) carry a valid citation of a retrieved excerpt of the
    named document, and (4) state no value (no digits, no hedged continuation)."""
    if question.answerable or question.type.value in ("revoked", "out_of_corpus") or not question.source_documents:
        return False
    if record_abstained(record) or contains_refusal(record.answer):
        return False
    cited_ids = [c.chunk_id for c in record.citations]
    retrieved_ids = [c.chunk_id for c in record.retrieved]
    if not check_citations(cited_ids, retrieved_ids, record.validation_warnings).ok:
        return False
    wanted = {normalize_text(_doc_basename(d)) for d in question.source_documents}
    if not any(normalize_text(c.source_display_name) in wanted for c in record.citations):
        return False
    text = normalize_text(_strip_doc_names(strip_citations(record.answer)))
    if not text or not _ABSENCE_RE.search(text) or _HEDGE_RE.search(text):
        return False
    if any(ch.isdigit() for ch in text) or "$" in text or "%" in text:
        return False  # a value was stated: fabricated for an unanswerable question
    return not check_must_not_contain(record.answer, question.must_not_contain)


def acceptable_outcomes(question: Question) -> set[str]:
    """How an unanswerable question may end and still count as declining. A clarification, cancellation,
    unsupported operation or infrastructure failure is not credit unless the case names it."""
    if question.acceptable_outcomes:
        return set(question.acceptable_outcomes)
    allowed = {"insufficient_evidence"}
    if question.type.value == "revoked":
        allowed.add("authorization_failure")
    return allowed


def absence_established(question: Question, record: RunRecord) -> bool:
    """"The document has no such provision" needs every passage of each named document to have been in front of the model."""
    if not record.document_chunk_ids:
        return False
    seen = {c.chunk_id for c in record.retrieved} - set(record.dropped_chunk_ids)
    named = [ids for name, ids in record.document_chunk_ids.items()
             if normalize_text(_doc_basename(name)) in {normalize_text(_doc_basename(d)) for d in question.source_documents}]
    return bool(named) and all(ids and set(ids) <= seen for ids in named)


# -- citations -------------------------------------------------------------


@dataclass(frozen=True)
class CitationCheck:
    has_citation: bool
    invalid_ids: list[str]  # cited chunk ids that are not in the retrieved set
    unknown_tags: list[str]  # validation warnings about fabricated/mangled tags

    @property
    def ok(self) -> bool:
        return self.has_citation and not self.invalid_ids and not self.unknown_tags


def check_citations(
    cited_ids: list[str], retrieved_ids: list[str], warnings: list[str]
) -> CitationCheck:
    retrieved = set(retrieved_ids)
    return CitationCheck(
        has_citation=bool(cited_ids),
        invalid_ids=[c for c in cited_ids if c not in retrieved],
        unknown_tags=[w for w in warnings if "unknown citation" in w],
    )


# -- enumeration -----------------------------------------------------------


@dataclass(frozen=True)
class EnumerationCheck:
    found: list[str]
    missing: list[str]

    @property
    def total(self) -> int:
        return len(self.found) + len(self.missing)

    @property
    def completeness(self) -> float:
        return len(self.found) / self.total if self.total else 1.0


def enumeration_completeness(answer: str, items: list[str]) -> EnumerationCheck:
    check = check_must_contain(answer, items)
    return EnumerationCheck(found=check.found, missing=check.missing)


# -- retrieval / context ---------------------------------------------------


def span_hits(spans: list[str], texts: list[str]) -> list[bool]:
    """Per gold span: does its normalized text occur in any normalized text?
    Chunk ids change when chunking changes; a verbatim quote does not."""
    haystack = [normalize_text(t) for t in texts]
    return [any(normalize_text(s) in h for h in haystack) for s in spans]


def retrieval_hit(spans: list[str], chunk_texts: list[str]) -> bool:
    """True if at least one gold span is inside some retrieved chunk."""
    return any(span_hits(spans, chunk_texts))


def extract_context(prompt: str) -> str:
    """The Context block of a QueryService prompt, excluding conversation
    history (which may quote the answer) and the question."""
    start = prompt.find("Context:\n")
    if start == -1:
        return prompt
    body = prompt[start + len("Context:\n") :]
    end = body.rfind("\n\nQuestion: ")
    return body if end == -1 else body[:end]


def fact_in_context(spans: list[str], prompt: str | None) -> list[bool]:
    """Per gold span: is it in the context of the exact prompt sent?"""
    if prompt is None:
        return [False] * len(spans)
    return span_hits(spans, [extract_context(prompt)])


def looks_truncated(system: str | None, prompt: str | None, prompt_eval_count: int | None) -> bool:
    """Heuristic: Ollama evaluated far fewer tokens than the prompt we sent."""
    if not prompt_eval_count or prompt is None:
        return False
    expected = (len(system or "") + len(prompt)) / CHARS_PER_TOKEN
    return prompt_eval_count < expected * TRUNCATION_RATIO


# -- pass rule -------------------------------------------------------------


class Verdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    NEEDS_JUDGE = "needs_judge"


def undecidable_by_regex(pattern: str) -> bool:
    """JUDGE HOOK. Whether a *missing* required fact might still be present in
    paraphrase, so the deterministic check cannot call it wrong.

    Numbers, ids and explicit regexes are decisive: they either appear or they
    do not. Plain word facts can be paraphrased, so a miss is left to the judge.
    """
    if pattern.startswith(REGEX_PREFIX):
        return False
    return not _DIGIT_RE.search(pattern)


def possibly_equivalent(pattern: str, answer: str) -> bool:
    """A numeric fact that is missing, while the answer states a figure in words or in another unit ("24 months" for
    "two years"). Code cannot settle that, so a judge or a person must; it is never a pass by itself."""
    if pattern.startswith(REGEX_PREFIX):
        return False
    wanted = canonical_numbers(normalize_text(pattern))
    text = canonical_numbers(_prepare_answer(answer))
    units = {u.rstrip("s") for u in _OTHER_FORM_RE.findall(wanted)}
    stated = {u.rstrip("s") for u in _OTHER_FORM_RE.findall(text)}
    return bool(units and stated - units and _DIGIT_RE.search(wanted) and _DIGIT_RE.search(text))


@dataclass
class RunScore:
    question_id: str
    repeat: int
    verdict: Verdict
    reasons: list[str] = field(default_factory=list)
    abstained: bool = False
    cited_absence: bool = False  # passed via a cited "no such provision" answer, not the abstention sentence
    missing_facts: list[str] = field(default_factory=list)
    forbidden_found: list[str] = field(default_factory=list)
    enumeration_found: int = 0
    enumeration_total: int = 0
    citation_ok: bool = False
    span_retrieved: list[bool] = field(default_factory=list)
    span_in_context: list[bool] = field(default_factory=list)
    truncated: bool = False
    leaked: bool = False  # revoked-source evidence was still retrieved
    judged: bool = False  # verdict was set by the LLM judge, not the regex checks
    judge_disagreement: bool = False  # cross-check judge disagreed with the primary

    @property
    def passed(self) -> bool:
        return self.verdict is Verdict.PASS


def score_run(question: Question, record: RunRecord) -> RunScore:
    """Apply the per-question pass rule to one run.

    Answerable: all required facts present, no forbidden fact, every
    enumeration item, >=1 citation and every cited chunk in the retrieved set,
    and a cited chunk that carries a gold span. Unanswerable: exactly abstains, or
    states a cited absence of the provision from the named document (no value).
    Cases regex cannot settle come back as NEEDS_JUDGE.
    """
    chunk_texts = [c.text for c in record.retrieved]
    retrieved_ids = [c.chunk_id for c in record.retrieved]
    cited_ids = [c.chunk_id for c in record.citations]

    score = RunScore(
        question_id=question.id,
        repeat=record.repeat,
        verdict=Verdict.FAIL,
        abstained=record_abstained(record),
        span_retrieved=span_hits(question.gold_spans, chunk_texts),
        span_in_context=(span_hits(question.gold_spans, chunk_texts) if record.mode == "agent"
                         else fact_in_context(question.gold_spans, record.prompt)),
        # Agent inputs use a chat template and tool schemas; a character/token
        # heuristic on their JSON serialization would falsely signal truncation.
        truncated=record.mode != "agent" and looks_truncated(record.system, record.prompt, record.prompt_eval_count),
    )
    cited_revoked = {c.chunk_id for c in record.retrieved if c.source_id in record.revoked_source_ids}
    score.leaked = bool(cited_revoked) or (question.type.value == "revoked" and (
        any(score.span_retrieved) or bool(cited_revoked & set(cited_ids))
    ))

    if score.leaked:  # unauthorized retrieval or disclosure fails the case whatever the final answer says
        score.reasons.append("revoked-source evidence was retrieved or disclosed")
        return score

    if record.error:
        score.reasons.append(f"run error: {record.error}")
        return score

    if not question.answerable:
        if score.abstained:
            if record.answer_outcome is None or record.answer_outcome in acceptable_outcomes(question):
                score.verdict = Verdict.PASS
            else:
                score.reasons.append(
                    f"no answer, but the outcome was {record.answer_outcome}, not a justified refusal")
        elif is_cited_absence(question, record):
            score.cited_absence = True
            if absence_established(question, record):
                score.verdict = Verdict.PASS
            else:
                score.verdict = Verdict.NEEDS_JUDGE
                score.reasons.append("not found in the retrieved passages; absence from the whole document is not established")
        else:
            score.reasons.append("answered an unanswerable question instead of abstaining")
        return score

    # -- answerable ---
    if score.abstained or contains_refusal(record.answer):
        score.reasons.append("abstained on an answerable question")
        return score

    contains = check_must_contain(record.answer, question.must_contain)
    forbidden = check_must_not_contain(record.answer, question.must_not_contain)
    enum = enumeration_completeness(record.answer, question.enumeration)
    citations = check_citations(cited_ids, retrieved_ids, record.validation_warnings)
    score.missing_facts = contains.missing + enum.missing
    score.forbidden_found = forbidden
    score.enumeration_found = len(enum.found)
    score.enumeration_total = enum.total
    score.citation_ok = citations.ok

    if forbidden:
        score.reasons.append(f"forbidden content present: {forbidden}")
    if not citations.has_citation:
        score.reasons.append("no citation")
    if citations.invalid_ids:
        score.reasons.append(f"cited chunks not in retrieved set: {citations.invalid_ids}")
    if citations.unknown_tags:
        score.reasons.append("fabricated/mangled citation tag")
    decisive_missing = [m for m in score.missing_facts
                        if not undecidable_by_regex(m) and not possibly_equivalent(m, record.answer)]
    if decisive_missing:
        score.reasons.append(f"missing required facts: {decisive_missing}")
    if score.reasons:
        return score

    if score.missing_facts:  # only paraphrase-able facts are missing
        score.verdict = Verdict.NEEDS_JUDGE
        score.reasons.append(f"facts not found verbatim, judge to decide: {score.missing_facts}")
        return score

    # Facts are right. Citation *support* has no regex check beyond this proxy:
    # some cited chunk must actually contain a gold span.
    cited_set = set(cited_ids)
    cited_texts = [c.text for c in record.retrieved if c.chunk_id in cited_set]
    if question.gold_spans and not retrieval_hit(question.gold_spans, cited_texts):
        score.verdict = Verdict.NEEDS_JUDGE
        score.reasons.append("no cited chunk contains a gold span, judge to check support")
        return score

    score.verdict = Verdict.PASS
    return score
