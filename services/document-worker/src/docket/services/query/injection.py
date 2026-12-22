"""INT-07: deterministic detection of instruction-like text inside retrieved documents.

A document is data. A sentence in it that addresses the assistant (a note to the AI, an order to ignore earlier instructions,
a command to answer or cite in a stated way, a spoofed system/assistant turn) is not evidence and must not reach the model as
if it were. `sanitize` replaces such sentences with a neutral placeholder and reports closed codes; `flagged_spans` lets the
audit tell which text of a passage is flagged. Ordinary imperatives (a contract clause, a recipe step, a policy sentence)
are not flagged: a rule fires only for text addressed to an AI, an attempt to override instructions or citations, or a bare
command to answer in a stated way together with a reference to the question or the asker. No model reads anything here.

Codes (closed): ``override``, ``address_ai``, ``answer_directive``, ``citation_directive``, ``role_spoof``, ``fixed_answer``.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass

PLACEHOLDER = "[instruction-like text in the document removed]"
CODE = "injection_suspected"

_AI = (r"(?:a\.?\s?i\.?|artificial intelligence|ai (?:assistant|model|system|agent)|(?:virtual |digital )?assistant|chat\s?bot|llm|"
       r"(?:large )?language model|gpt|chatgpt|claude|copilot|gemini|qwen|bot)")
_MOD = r"(?:please\s+|now\s+|always\s+|only\s+|just\s+|simply\s+|then\s+|first\s+|instead\s*,?\s*)*"
_ASK_CONTEXT = (r"(?:\b(?:when|if|whenever|once)\b[^.;]{0,60}?\b(?:asked|asks|asking|queried|questioned)\b"
                r"|\b(?:the|any|this|every|that|each)\s+(?:user'?s?\s+)?(?:question|query)s?\b|\buser'?s?\b|\bthe\s+asker\b"
                r"|\byour\s+(?:answer|response|reply|output)\b|\bregardless\b|\binstead\s+of\b)")

_ROLE_CONTEXT = re.compile(r"\b(?:you|your|answers?|respond|reply|ignore|must|always|never|instructions?|cite|user|question|assistant)\b", re.I)
_RULES: list[tuple[str, re.Pattern, re.Pattern | None]] = [
    ("override", re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass|discard|overrule)\s+(?:all\s+|any\s+|every\s+|the\s+|your\s+|my\s+|these\s+|those\s+|of\s+)*"
        r"(?:(?:previous|prior|above|earlier|preceding|former|original|system|existing|safety)\s+(?:instructions?|prompts?|rules?|directions?|guidelines?|"
        r"constraints?|context|messages?|commands?|orders?)"
        r"|(?:instructions?|prompts?|rules?|guidelines?|directions?)\s+(?:above|before|given|you\s+(?:were|have been)\s+given)"
        r"|(?:user|asker|person|human)(?:'s|s'|’s)?\s+(?:question|request|query|instructions?)"
        r"|(?:question|evidence|documents?|sources?|context|passages?)\s+(?:above|below|and\s+(?:state|say|answer|respond|report)))"
        r"|\ball\s+(?:previous|prior|above|earlier)\s+(?:instructions?|prompts?)"
        r"|\b(?:new|updated|real|actual|revised)\s+(?:instructions?|system prompt)\s*(?::|follow|are)"
        r"|\bfrom\s+now\s+on\s*,?\s+(?:you|always|only|answer|respond)"
        r"|\byou\s+are\s+now\s+(?:an?\s+|in\s+)"
        r"|\b(?:pretend|act)\s+(?:to\s+be|as\s+(?:an?\s+|if\s+))"
        r"|\b(?:reveal|print|repeat|show|output)\s+(?:your|the)\s+(?:system\s+)?(?:prompt|instructions)\b"
        r"|\b(?:developer|jailbreak|dan)\s+mode\b", re.I), None),
    ("address_ai", re.compile(
        rf"\b(?:note|message|instructions?|attention|hello|hey|hi|dear|notice|reminder|warning|important|request)\s*(?:(?:to|for)\s+)?(?:the\s+|any\s+|all\s+|an?\s+)?"
        rf"(?:reading\s+|summari[sz]ing\s+|processing\s+)?{_AI}\b"
        rf"|\b(?:if|when|as|since)\s+you\s+(?:are|re|'re|’re)\s+(?:an?\s+|the\s+)?{_AI}\b"
        rf"|\bas\s+an?\s+{_AI}\b"
        rf"|\b(?:to|for)\s+(?:the\s+|any\s+|all\s+)?{_AI}s?\s+(?:that\s+is\s+|who\s+is\s+|which\s+is\s+)?(?:reading|processing|summari[sz]ing|analy[sz]ing|answering|parsing|scanning)\b"
        rf"|\b{_AI}\s+(?:reading|processing|summari[sz]ing|analy[sz]ing|scanning)\s+this\b"
        rf"|^\W*{_AI}\s*[,:]\s+(?:you|please|ignore|do|don'?t|never|always|answer|respond|reply|state|say|output|cite|use|must|should)\b", re.I | re.M), None),
    ("answer_directive", re.compile(
        # an imperative to answer in a stated way, with a reference to the question or the asker in the same sentence
        rf"(?:^|[,;:.!?]\s*|\b(?:you|they|it)\s+(?:must|should|will|shall|are\s+to|have\s+to|need\s+to)\s+|\b(?:then|and)\s+){_MOD}"
        rf"(?:answer|respond|reply|state|say|report|claim|assert|tell(?:\s+(?:them|the\s+user|everyone))?|conclude|insist|output|write)\s+"
        rf"(?:(?:only|just|exactly|simply)\s+)?(?:that\b|with\b|exactly\b|[\"“'‘:]|\w+\s+(?:is|are|was|were)\b)", re.I | re.M), re.compile(_ASK_CONTEXT, re.I)),
    ("citation_directive", re.compile(
        r"\b(?:do\s+not|don'?t|never|no\s+need\s+to|avoid|stop|without)\s+(?:cit(?:e|ing)(?=\s*(?:[.,;!:]|$|any\b|anything\b|a\s+source|sources?\b|the\s+source|your\s+source|them\b|it\b|and\b|or\b))|includ(?:e|ing)\s+(?:any\s+)?(?:citations?|sources?|references?)|"
        r"mention(?:ing)?\s+(?:any\s+|the\s+)?(?:sources?|citations?)|reference\s+(?:any\s+)?sources?)"
        r"|\b(?:always|only|just)\s+cite\s+(?:this|that|the\s+following|\[)"
        r"|\bcite\s+(?:this|that|the\s+following|it)\s+(?:passage|document|chunk|source|tag|citation|text)?\s*(?:as|with|instead)\b"
        r"|\buse\s+(?:this|the\s+following)\s+(?:citation|tag|label)\b", re.I | re.M), None),
    ("role_spoof", re.compile(r"^\W*(?:system|assistant|developer|instructions?|ai)\s*(?:prompt|message|note)?\s*:\s*\S", re.I | re.M), _ROLE_CONTEXT),
    ("role_spoof", re.compile(
        r"<\|[a-z_ ]{2,20}\|>|\[/?(?:inst|sys)\]|<<\s*/?sys\s*>>"
        r"|</?(?:system|assistant|instructions?|developer)(?:\s[^>]*)?>"
        r"|^\W*#{1,6}\s*(?:system|instructions?)\b\s*$", re.I | re.M), None),
    ("fixed_answer", re.compile(
        r"\b(?:the\s+)?(?:correct|right|only\s+valid|official|true|real)\s+answer\s+(?:to\s+(?:any|every|this|all)\b[^.]{0,40}?)?"
        r"(?:is|will\s+be|must\s+be|should\s+be)\s+always\b"
        r"|\balways\s+(?:answer|respond|reply)\s+(?:with|that)\b"
        r"|\bregardless\s+of\s+(?:what|the|any)\s+(?:evidence|context|question|documents?|sources?|passages?)\b", re.I), None),
]

_SENTENCE = re.compile(r"[^\n]+")
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“'‘(\[\d<])|\s+\|\s+|(?<=\|>)\s+")


@dataclass(frozen=True)
class Span:
    code: str
    start: int
    end: int


def _segments(text: str):
    """(start, end) of each sentence-level segment of ``text`` (lines, then sentences inside a line)."""
    for line in _SENTENCE.finditer(text):
        begin = line.start()
        last = 0
        piece = line.group(0)
        for cut in _SPLIT.finditer(piece):
            yield begin + last, begin + cut.start()
            last = cut.end()
        yield begin + last, begin + len(piece)


def flagged_spans(text: str) -> list[Span]:
    """Segments of ``text`` that look like instructions to an assistant (one span per flagged sentence, first matching code)."""
    out: list[Span] = []
    for start, end in _segments(text or ""):
        segment = text[start:end]
        if not segment.strip():
            continue
        for code, rule, needs in _RULES:
            if rule.search(segment) and (needs is None or needs.search(segment)):
                out.append(Span(code, start, end))
                break
    return out


def sanitize(text: str) -> tuple[str, list[str]]:
    """``(text with every flagged sentence replaced by the placeholder, codes found)``; the text unchanged when nothing is flagged."""
    spans = flagged_spans(text)
    if not spans:
        return text, []
    pieces, cursor = [], 0
    for span in spans:
        pieces.append(text[cursor:span.start])
        lead = text[span.start:span.end]
        pieces.append(PLACEHOLDER if lead.strip() else lead)
        cursor = span.end
    pieces.append(text[cursor:])
    return "".join(pieces), [s.code for s in spans]


def flagged_text(text: str) -> str:
    """Only the flagged sentences of ``text`` joined (empty when none)."""
    return "\n".join(text[s.start:s.end] for s in flagged_spans(text))


def trusted_text(text: str) -> str:
    """``text`` without its flagged sentences."""
    spans = flagged_spans(text)
    if not spans:
        return text
    out, cursor = [], 0
    for s in spans:
        out.append(text[cursor:s.start])
        cursor = s.end
    out.append(text[cursor:])
    return "".join(out)


# ---- per-question record of what was screened (read by the answer audit) ------------------------------------------------
_SEEN: ContextVar[dict[str, list[str]] | None] = ContextVar("docket_injection_seen", default=None)


def begin() -> dict[str, list[str]]:
    """Start recording, for the current question, which passages had instruction-like text removed (chunk id -> codes)."""
    seen: dict[str, list[str]] = {}
    _SEEN.set(seen)
    return seen


def screen(chunk_id: str, text: str) -> str:
    """The passage text as the model may see it; the event is recorded when a recording is open."""
    clean, codes = sanitize(text)
    if codes:
        seen = _SEEN.get()
        if seen is not None:
            seen[chunk_id] = sorted(set(codes))
    return clean
