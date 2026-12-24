"""E6.2 required-evidence coverage guard (experimental, default off; needs the unified engine).

The unified engine checks that evidence exists for every document a question names. This adds the missing second
axis: for every (document x requested fact), does a retrieved passage of that document plausibly address the fact?

Everything here is deterministic and makes no model call. A question is only decomposed when BOTH sides are reliable:

* the requested facts come from a small closed vocabulary ("initial term", "governing law", "effective date" ...),
  and the passage-side check reuses the contract-field extractors in `docket.knowledge.documents.fields`;
* the documents are the ones the unified plan already resolved, or organisation names typed in the question whose
  distinctive word opens exactly one in-scope document (a party-line alias; ambiguous or absent names stay unresolved).

Anything else is `undecomposed` and the ordinary path runs unchanged. A requirement that stays unsupported after the
single scoped retry becomes a limitation: the model is told the passage was not retrieved, and code appends a note
that says only that it was not found in the retrieved evidence (never that the document lacks it).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from docket.knowledge.documents import fields as F
from docket.knowledge.documents.identity_first import normalise

COMPLETE = "complete"
PARTIAL = "partial"
UNRESOLVED = "unresolved"
MISSING = "missing"

MAX_FACTS = 4
MAX_DOCUMENTS = 4


def _extract(name: str) -> Callable[[list[F.ChunkText]], list[F.FieldValue]]:
    return getattr(F, name)


@dataclass(frozen=True)
class Fact:
    key: str
    label: str  # shown in notes: a fixed phrase, never text from a document
    ask: re.Pattern[str]  # question side
    strong: re.Pattern[str] | None  # passage side: states the fact
    weak: re.Pattern[str]  # passage side: is about the fact
    search: str  # retrieval vocabulary for the scoped retry
    extractor: str | None = None  # `fields.py` extractor; a hit with confidence >= 0.7 is COMPLETE


def _p(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


FACTS: tuple[Fact, ...] = (
    Fact(
        "term", "the term", _p(r"\b(?:initial|primary|original)\s+terms?\b|\bterm\s+of\s+(?:the|this)\b|\bhow\s+long\b[^?]{0,40}\bterm\b|\bduration\b"),
        _p(r"\b(?:initial|primary|original)\s+term\b[^.]{0,120}\b(?:of|for|shall|will|is)\b[^.]{0,80}\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\b[^.]{0,30}\b(?:days?|weeks?|months?|years?)\b"
           r"|\bterm\s+of\s+this\s+(?:agreement|contract)\b[^.]{0,160}\b(?:years?|months?|until|through)\b"),
        _p(r"\b(?:initial|primary|original)\s+term\b|\bterm\s+of\s+this\s+(?:agreement|contract)\b|\bterm\s+and\s+termination\b|\bcommenc\w+\b[^.]{0,60}\b(?:expire|continue)\w*"),
        "initial term of this agreement shall commence and continue for a period of years term and termination",
        "extract_term",
    ),
    Fact(
        "governing_law", "the governing law", _p(r"\bgoverning\s+law\b|\bgoverned\s+by\b|\bwhich\s+(?:state'?s?\s+)?laws?\b|\bwhat\s+law\b|\bjurisdiction\b"),
        _p(r"\bgoverned\s+by\b[^.]{0,80}\blaws?\b|\blaws?\s+of\s+the\s+(?:state|commonwealth|republic|kingdom)\b|\bgoverning\s+law\b"),
        _p(r"\bgovern\w*\b|\bgoverning\s+law\b|\bchoice\s+of\s+law\b|\bjurisdiction\b|\bconstrued\s+in\s+accordance\b"),
        "governing law this agreement shall be governed by and construed in accordance with the laws of",
        "extract_governing_law",
    ),
    Fact(
        "effective_date", "the effective date", _p(r"\beffective\s+date\b|\bwhen\s+(?:did|does|was)\b[^?]{0,60}\b(?:take\s+effect|become\s+effective|commence)"),
        _p(r"\beffective\s+(?:as\s+of\s+)?(?:date\b|on\b)|\bdated\s+as\s+of\b|\beffective\s+date\b"),
        _p(r"\beffective\b|\bdated\b"),
        "effective date of this agreement entered into as of",
        "extract_effective_date",
    ),
    Fact(
        "renewal", "the renewal terms", _p(r"\brenew(?:s|al|als|ed)?\b|\bauto-?renew"),
        _p(r"\b(?:renew\w*|extend\w*)\b[^.]{0,120}\b(?:successive|additional|further|period|term)\b"),
        _p(r"\brenew\w*\b|\bextend\w*\b"),
        "renewal automatically renew successive additional term unless notice",
        "extract_renewal",
    ),
    Fact(
        "notice_period", "the notice period", _p(r"\bnotice\s+period\b|\bhow\s+(?:much|many\s+days?'?)\s+(?:prior\s+|written\s+)?notice\b|\bnotice\b[^?]{0,40}\bterminat"),
        _p(r"\b(?:written\s+)?notice\b[^.]{0,120}\b\d+\)?\s*(?:days?|months?)\b|\b(?:\d+|thirty|sixty|ninety)\)?[\s-]*(?:days?|months?)[^.]{0,40}\bnotice\b"),
        _p(r"\bnotice\b[^.]{0,80}\bterminat\w*|\bterminat\w*\b[^.]{0,80}\bnotice\b"),
        "termination upon written notice days prior notice terminate this agreement",
        "extract_notice_period",
    ),
    Fact(
        "liability_cap", "the liability cap", _p(r"\bliability\s+cap\b|\bcap\b[^?]{0,30}\bliabilit|\b(?:limit(?:ation)?|maximum)\b[^?]{0,20}\bliabilit"),
        _p(r"\bliabilit\w*\b[^.]{0,120}(?:\$|\bexceed\b|\bcap\b|\bshall\s+not\b)"),
        _p(r"\bliabilit\w*\b|\blimitation\s+of\b"),
        "limitation of liability aggregate liability shall not exceed",
        "extract_liability_cap",
    ),
    Fact(
        "payment", "the payment terms", _p(r"\bpayment\s+(?:terms|date|due)\b|\bwhen\s+(?:is|are)\b[^?]{0,40}\bpayments?\s+due\b|\bpayable\b|\bdue\s+date\b"),
        _p(r"\bpay(?:ment|able|s)?\b[^.]{0,100}\b(?:within|due|net)\b[^.]{0,40}\b\d+|\bnet\s+\d+\b"),
        _p(r"\bpay(?:ment|ments|able)\b|\binvoice\w*\b"),
        "payment terms invoices payable within days of receipt",
        None,
    ),
)

_SUFFIX = (
    r"(?:Inc|Incorporated|Ltd|Limited|LLC|L\.L\.C|LLP|LP|L\.P|Corp|Corporation|Company|Co|GmbH|AG|plc|PLC|N\.V|S\.A|Pty|Holdings)"
)
_ORG = re.compile(
    r"(?<![\w])((?:[A-Z][\w&'’\-]*\.?)(?:[ ,]+(?:\([A-Za-z.]{1,12}\)|[A-Z&][\w&'’\-]*\.?|[a-z]+[A-Z][\w&'’\-]*|(?:of|and|&)(?=\s+[A-Z])))*?[ ,]+"
    + _SUFFIX
    + r"\b\.?)"
)
_NOISE_START = frozenset({"what", "which", "who", "when", "how", "where", "compare", "under", "between", "the", "and"})
_SUFFIX_WORDS = frozenset(
    ["inc", "incorporated", "ltd", "limited", "llc", "l.l.c", "llp", "lp", "l.p", "corp", "corporation", "company", "co", "gmbh", "ag", "plc", "n.v", "s.a", "pty", "holdings"]
)


def requested_facts(question: str) -> list[Fact]:
    """The facts the question asks for, in order, from the closed vocabulary. More than MAX_FACTS is not a
    reliable decomposition and returns nothing."""
    found = [f for f in FACTS if f.ask.search(question)]
    # "term" must not be claimed by a notice-to-terminate or renewal question alone.
    keys = {f.key for f in found}
    if "term" in keys and keys & {"renewal", "notice_period"} and not re.search(r"\b(?:initial|primary|original)\s+terms?\b|\bterm\s+of\b", question, re.IGNORECASE):
        found = [f for f in found if f.key != "term"]
    return found if 0 < len(found) <= MAX_FACTS else []


def organisation_cores(question: str) -> list[tuple[str, tuple[str, ...]]]:
    """Organisation names typed in the question as (as written, distinctive words): the name without its corporate
    suffix and without parenthetical country tags, so "Fonterra (USA) Inc." is looked up as "fonterra"."""
    out: list[tuple[str, tuple[str, ...]]] = []
    for m in _ORG.finditer(question):
        written = m.group(1).strip(" ,")
        words = [w for w in re.findall(r"\([^)]*\)|[^\s,]+", written) if not w.startswith("(")]
        while words and words[0].casefold().rstrip(".") in _NOISE_START | _SUFFIX_WORDS:
            words.pop(0)
        while words and words[-1].casefold().rstrip(".") in _SUFFIX_WORDS:
            words.pop()
        tokens = tuple(normalise(" ".join(words)))
        if tokens and any(len(t) >= 4 for t in tokens) and (written, tokens) not in out:
            out.append((written, tokens))
    return out


def _holds(opening: Sequence[str], needle: Sequence[str]) -> bool:
    n = len(needle)
    return n > 0 and any(tuple(opening[i : i + n]) == tuple(needle) for i in range(len(opening) - n + 1))


def alias_documents(
    cores: Sequence[tuple[str, tuple[str, ...]]],
    openings: dict[str, str],  # version id -> text of the document's opening passages
    group_of: dict[str, str],  # version id -> key shared by byte-identical versions
    taken: Iterable[str] = (),  # versions the unified plan already resolved
) -> tuple[list[tuple[str, tuple[str, ...]]], list[dict[str, Any]]]:
    """Resolve each organisation name to the ONE document whose opening names it. Returns ([(label, versions)],
    unresolved). A name found in no opening, in several documents, or only in a document already resolved for another
    reason is reported unresolved and never guessed."""
    tokens = {v: normalise(t) for v, t in openings.items()}
    taken_groups = {group_of[v] for v in taken if v in group_of}
    resolved: list[tuple[str, tuple[str, ...]]] = []
    unresolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for written, core in cores:
        holders = {group_of[v] for v, toks in tokens.items() if v in group_of and _holds(toks, core)}
        if len(holders) == 1:
            (key,) = holders
            if key in taken_groups or key in seen:
                continue  # that document is already a requirement (or was claimed by an earlier name)
            seen.add(key)
            versions = tuple(sorted(v for v, g in group_of.items() if g == key and v in openings))
            resolved.append((written, versions))
        else:
            unresolved.append({"name": written, "reason": "no document opens with it" if not holders else "several documents"})
    return resolved, unresolved


@dataclass(frozen=True)
class Document:
    label: str  # the name the user typed, or the file name
    versions: tuple[str, ...]


@dataclass(frozen=True)
class Decomposition:
    facts: tuple[Fact, ...]
    documents: tuple[Document, ...]
    unresolved: tuple[dict[str, Any], ...] = ()
    source: str = ""

    @property
    def reliable(self) -> bool:
        return bool(self.facts) and bool(self.documents) and len(self.documents) <= MAX_DOCUMENTS

    def record(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": "decomposed" if self.reliable else "undecomposed",
            "facts": [f.key for f in self.facts], "documents": [d.label for d in self.documents], "source": self.source,
        }
        if self.unresolved:
            out["unresolved"] = list(self.unresolved)
        return out


def classify_passage(fact: Fact, text: str, chunk_id: str = "c", heading: str | None = None) -> str:
    """COMPLETE when an extractor or the strong pattern finds the fact stated, PARTIAL when the passage is about it,
    else MISSING. Deterministic."""
    if fact.extractor:
        try:
            hits = _extract(fact.extractor)([F.ChunkText(chunk_id, text, 0, heading)])
        except Exception:  # noqa: BLE001 -- an extractor failure is "no hit", not an error
            hits = []
        if any(h.confidence >= 0.7 for h in hits):
            return COMPLETE
    if fact.strong is not None and fact.strong.search(text):
        return COMPLETE
    if fact.weak.search(text) or (heading and fact.weak.search(heading)):
        return PARTIAL
    return MISSING


_RANK = {MISSING: 0, PARTIAL: 1, COMPLETE: 2}


def assess(decomp: Decomposition, evidence: Sequence[Any]) -> list[dict[str, Any]]:
    """One row per (document x fact): the best status over the retrieved passages of that document."""
    rows: list[dict[str, Any]] = []
    for doc in decomp.documents:
        mine = [e for e in evidence if e.evidence_version_id in doc.versions]
        for fact in decomp.facts:
            best, hits = MISSING, 0
            for e in mine:
                status = classify_passage(fact, e.text, e.chunk_id, getattr(e, "heading", None))
                if status != MISSING:
                    hits += 1
                if _RANK[status] > _RANK[best]:
                    best = status
            rows.append({"document": doc.label, "fact": fact.key, "status": best, "passages": len(mine), "supporting": hits})
    return rows


def needs_retry(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r["status"] in (MISSING, PARTIAL)]


def retry_query(facts: Iterable[Fact]) -> str:
    return " ".join(dict.fromkeys(f.search for f in facts))


def _clean(value: str) -> str:
    """A document label for prose: no markup characters, no file extension, underscores as spaces."""
    value = re.sub(r"\.(?:pdf|docx?|txt|xlsx?|csv|pptx?|html?|md)$", "", value.strip(), flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", re.sub(r"[\[\]\r\n\"<>`_]", " ", value)).strip()[:90]


def limitations(rows: Sequence[dict[str, Any]], labels: dict[str, str]) -> list[dict[str, Any]]:
    """What stays unsupported after the retry. `labels` maps a fact key to its fixed phrase."""
    return [
        {"document": r["document"], "fact": r["fact"], "status": r["status"], "what": labels.get(r["fact"], r["fact"])}
        for r in rows if r["status"] in (MISSING, PARTIAL)
    ]


def model_instruction(items: Sequence[dict[str, Any]]) -> str:
    """Appended to the system prompt. Only fixed phrases and a cleaned document label; no document text."""
    lines = [
        f"- {i['what']} for \"{_clean(i['document'])}\" "
        + ("(no retrieved passage addresses it)" if i["status"] == MISSING else "(retrieved passages only touch on it and may not state it)")
        for i in items
    ]
    return (
        "\n\nEVIDENCE LIMITATION (from the retrieval check, not from the question): the retrieved passages may not "
        "contain the following requested information:\n" + "\n".join(lines) + "\n"
        "For each item, do not guess or infer it from other documents or from unrelated passages. If no passage "
        "you were given states it, say plainly that it was not found in the retrieved evidence, and still answer "
        "every other part of the question from the passages that do support it."
    )


def limitation_note(items: Sequence[dict[str, Any]]) -> str:
    """Code-built note appended to the answer. It never says the document lacks the information."""
    parts = [f"{i['what']} for \"{_clean(i['document'])}\"" for i in items]
    joined = parts[0] if len(parts) == 1 else "; ".join(parts)
    return (
        f"Note: the retrieved evidence did not clearly include {joined}. That reflects what was retrieved for this "
        "question, not necessarily what the document says, so treat the answer above as incomplete on this point."
    )
