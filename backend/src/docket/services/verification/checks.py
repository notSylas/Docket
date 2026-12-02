"""Deterministic claim checks.

Each check looks at one claim and the evidence that claim cites. It returns
CONTRADICTED only when the evidence states something explicit that cannot hold
together with the claim (a different number bound to the same words, a
different jurisdiction in the governing-law clause, ...). When it cannot tell
it returns INSUFFICIENT or nothing, and the semantic verifier (if enabled)
decides. A check that finds the claim's values written in the evidence returns
INSUFFICIENT with ``grounded=True``: finding a value is not the same as the
evidence supporting the claim, so deterministic checks alone never certify a
sentence, except a quotation that appears verbatim in the evidence and a
recorded calculation that recomputes to the claimed result.

Keyword overlap is deliberately never treated as support.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from docket.services.tables.units import parse_amount
from docket.services.verification.models import Claim, EvidenceItem, Provenance, Verdict
from docket.services.verification.values import (
    DOLLARS,
    NumberMention,
    ROLE_CUE_RE,
    content_words,
    distinctive_tokens,
    stems,
    mask_dates,
    norm_ws,
    parse_dates,
    parse_jurisdictions,
    parse_numbers,
    parse_party_names,
)


@dataclass(frozen=True)
class Finding:
    verdict: Verdict
    reason: str
    provenance: Provenance | None = None
    evidence_text: str | None = None
    grounded: bool = False  # the claim's values were found in the evidence
    blocking: bool = False  # a value is absent: a semantic SUPPORTED must not override this


def _excerpt(text: str, needle: str | None = None, width: int = 220) -> str:
    text = norm_ws(text)
    if needle:
        at = text.lower().find(needle.lower())
        if at >= 0:
            lo = max(0, at - width // 2)
            return text[lo : lo + width]
    return text[:width]


# ---------------------------------------------------------------- sources

def check_source(
    claim: Claim, cited: Sequence[EvidenceItem], authorized: Sequence[EvidenceItem]
) -> Finding | None:
    """A claim must cite passages of the authorized evidence set, and the
    document it names (when it names one by file name) must be the cited one."""
    if claim.citation_scope == "answer":
        return None
    known = {e.label for e in authorized}
    unknown = [label for label in claim.citation_labels if label not in known]
    if unknown:
        return Finding(Verdict.CONTRADICTED, f"cites a passage outside the authorized evidence: {unknown[0]}")
    if not cited:
        return None
    cited_docs = {e.document.casefold() for e in cited}
    text = claim.text.casefold()
    named = {e.document.casefold() for e in authorized if e.document and e.document.casefold() in text}
    wrong = sorted(named - cited_docs)
    if wrong and not (named & cited_docs):
        return Finding(Verdict.CONTRADICTED, f"names {wrong[0]} but cites a passage of a different document")
    return None


# ---------------------------------------------------------------- numbers

def _units_compatible(a: NumberMention, b: NumberMention) -> bool:
    if a.percent != b.percent:
        return False
    if a.currency and b.currency:
        return a.currency == b.currency or (a.currency in DOLLARS and b.currency in DOLLARS)
    if a.currency or b.currency:
        return False
    if a.time_unit and b.time_unit:
        return a.time_unit == b.time_unit
    return True


def _same_unit_key(a: NumberMention, b: NumberMention) -> bool:
    if a.percent or b.percent:
        return a.percent and b.percent
    if a.currency or b.currency:
        return bool(a.currency and b.currency) and (
            a.currency == b.currency or (a.currency in DOLLARS and b.currency in DOLLARS)
        )
    return a.time_unit == b.time_unit


def _unique_best(pool, *, key, score):
    """The best-scoring item when exactly one distinct value (by ``key``) has the
    top score and that score beats every other value's; otherwise None."""
    if not pool:
        return None
    top: dict = {}
    for p in pool:
        top[key(p)] = max(top.get(key(p), 0), score(p))
    ranked = sorted(top.items(), key=lambda kv: -kv[1])
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    return max((p for p in pool if key(p) == ranked[0][0]), key=score)


def _show(m: NumberMention) -> str:
    return norm_ws(m.raw)


def check_numbers(claim: Claim, cited: Sequence[EvidenceItem]) -> Finding | None:
    mentions = parse_numbers(mask_dates(claim.text))
    if not mentions:
        return None
    evidence = [(item, m) for item in cited for m in parse_numbers(mask_dates(item.text))]
    provenance = Provenance.EXTRACTED
    blocking: str | None = None
    for c in mentions:
        same = [(i, e) for i, e in evidence if e.value == c.value]
        compatible = [(i, e) for i, e in same if _units_compatible(c, e)]
        if compatible:
            if any(norm_ws(e.raw).lower() != _show(c).lower() for _, e in compatible) and not any(
                norm_ws(e.raw).lower() == _show(c).lower() for _, e in compatible
            ):
                provenance = Provenance.NORMALIZED
            continue
        if same:
            bound = [(i, e) for i, e in same if e.context & c.context]
            if bound:
                i, e = bound[0]
                return Finding(
                    Verdict.CONTRADICTED,
                    f"unit mismatch: claim says {_show(c)} but the cited evidence has {_show(e)}",
                    evidence_text=_excerpt(i.text, e.raw),
                )
            blocking = blocking or f"{_show(c)} appears in the evidence with a different unit"
            continue
        need = 1 if c.unit_key else 2
        pool = [(i, e, len(stems(e.context) & stems(c.context)))
                for i, e in evidence if _same_unit_key(c, e)]
        pool = [p for p in pool if p[2] >= need]
        best = _unique_best(pool, key=lambda p: p[1].value, score=lambda p: p[2])
        distinct = {p[1].value for p in pool}
        if best is not None:
            i, e, _ = best
            return Finding(
                Verdict.CONTRADICTED,
                f"claim says {_show(c)} but the cited evidence states {_show(e)} for the same "
                f"terms ({', '.join(sorted(e.context & c.context)[:3])})",
                evidence_text=_excerpt(i.text, e.raw),
            )
        blocking = blocking or (
            f"{_show(c)} matches several different figures in the evidence" if distinct
            else f"{_show(c)} is not found in the cited evidence"
        )
    if blocking:
        return Finding(Verdict.INSUFFICIENT, blocking, blocking=True)
    return Finding(Verdict.INSUFFICIENT, "numbers found in the cited evidence; meaning not checked",
                   provenance=provenance, grounded=True)


# ------------------------------------------------------------------ dates

_DATE_CLASSES = {
    "start": ("effect", "commenc", "start", "dated", "enter", "execut"),
    "end": ("expir", "terminat", "end", "until", "through"),
    "renew": ("renew",),
    "due": ("due", "payabl"),
}


def _date_classes(words: frozenset[str]) -> set[str]:
    return {k for k, stems in _DATE_CLASSES.items() if any(w.startswith(s) for w in words for s in stems)}


def check_dates(claim: Claim, cited: Sequence[EvidenceItem]) -> Finding | None:
    claim_dates = parse_dates(claim.text)
    if not claim_dates:
        return None
    sentence_words = content_words(claim.text)
    sentence_classes = _date_classes(sentence_words)
    evidence = [(item, d) for item in cited for d in parse_dates(item.text)]
    provenance = Provenance.EXTRACTED
    blocking: str | None = None
    for c in claim_dates:
        hits = [(i, e) for i, e in evidence if e.isos & c.isos]
        if hits:
            written = claim.text[c.span[0] : c.span[1]].lower()
            if not any(written in norm_ws(i.text).lower() for i, _ in hits):
                provenance = Provenance.NORMALIZED
            continue
        classes = _date_classes(c.context) or sentence_classes
        wanted = stems(sentence_words | c.context)
        pool = [(i, e, len(stems(e.context) & wanted)) for i, e in evidence if classes & _date_classes(e.context)]
        distinct = {p[1].isos for p in pool}
        best = _unique_best(pool, key=lambda p: p[1].isos, score=lambda p: p[2])
        if best is not None:
            i, e, _ = best
            return Finding(
                Verdict.CONTRADICTED,
                f"claim gives {', '.join(sorted(c.isos))} but the cited evidence gives {', '.join(sorted(e.isos))} "
                f"for the same event ({', '.join(sorted(classes & _date_classes(e.context)))})",
                evidence_text=_excerpt(i.text, i.text[e.span[0] : e.span[1]]),
            )
        blocking = blocking or (
            "the date matches several different dates in the evidence" if distinct
            else f"date {', '.join(sorted(c.isos))} is not found in the cited evidence"
        )
    if blocking:
        return Finding(Verdict.INSUFFICIENT, blocking, blocking=True)
    return Finding(Verdict.INSUFFICIENT, "dates found in the cited evidence; meaning not checked",
                   provenance=provenance, grounded=True)


# ---------------------------------------------------------- governing law

def check_governing_law(claim: Claim, cited: Sequence[EvidenceItem]) -> Finding | None:
    claimed = parse_jurisdictions(claim.text)
    if not claimed:
        return None
    stated: list[str] = []
    for item in cited:
        for place in parse_jurisdictions(item.text):
            if place not in stated:
                stated.append(place)
    if not stated:
        return Finding(Verdict.INSUFFICIENT, "no governing-law statement was read in the cited evidence", blocking=True)
    missing = [c for c in claimed if c not in stated]
    if missing:
        item = next((i for i in cited if parse_jurisdictions(i.text)), cited[0])
        return Finding(
            Verdict.CONTRADICTED,
            f"claim says the law of {missing[0]} governs but the cited governing-law text names {', '.join(stated)}",
            evidence_text=_excerpt(item.text, "law"),
        )
    return Finding(Verdict.INSUFFICIENT, "jurisdiction found in the cited evidence; meaning not checked",
                   provenance=Provenance.EXTRACTED, grounded=True)


# ---------------------------------------------------------------- parties

def check_parties(claim: Claim, cited: Sequence[EvidenceItem]) -> Finding | None:
    """Only where unambiguous: a claimed party (a name with a legal suffix) none
    of whose distinctive words occur in the cited evidence or its document name,
    while that evidence names other parties in a party/role context."""
    names = parse_party_names(claim.text)
    if not names or not ROLE_CUE_RE.search(claim.text):
        return None
    haystack = " ".join(f"{i.text} {i.document}" for i in cited).lower()
    tokens = set(re.findall(r"[a-z0-9]+", haystack))
    absent = [n for n in names if not (distinctive_tokens(n) & tokens)]
    if not absent:
        return Finding(Verdict.INSUFFICIENT, "party names found in the cited evidence; role not checked",
                       provenance=Provenance.EXTRACTED, grounded=True)
    others = [n for i in cited for n in parse_party_names(i.text)]
    if others and any(ROLE_CUE_RE.search(i.text) for i in cited):
        return Finding(
            Verdict.CONTRADICTED,
            f"party {absent[0]} appears nowhere in the cited evidence, which names {others[0]} in the party context",
            evidence_text=_excerpt(next(i.text for i in cited if parse_party_names(i.text)), others[0]),
        )
    return Finding(Verdict.INSUFFICIENT, f"party {absent[0]} is not found in the cited evidence", blocking=True)


# ----------------------------------------------------------------- quotes

_QUOTE_CHARS = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", " ": " "})


def _flat(text: str) -> str:
    return norm_ws(text.translate(_QUOTE_CHARS)).casefold()


_ELISION_RE = re.compile(r"\.{3,}|\u2026|\[\s*\.{3}\s*\]")


def check_verbatim(claim: Claim, cited: Sequence[EvidenceItem]) -> Finding | None:
    """SUPPORTED when the claim is itself a quotation present verbatim in the
    cited evidence (it asserts only that the document says this). Elisions
    ("...") split the quotation into pieces that must each be present."""
    body = _flat(claim.text).strip(" -*\"'.:;")
    pieces = [p.strip(" -*\"'.:;,") for p in _ELISION_RE.split(body)]
    pieces = [p for p in pieces if len(p) >= 12]
    if not pieces or max(len(p) for p in pieces) < 30:
        return None
    for item in cited:
        flat = _flat(item.text)
        if all(p in flat for p in pieces):
            return Finding(Verdict.SUPPORTED, "the claim is a verbatim quotation of the cited passage",
                           provenance=Provenance.EXTRACTED, evidence_text=_excerpt(item.text, pieces[0][:40]))
    return None


# ----------------------------------------------------- recorded calculation

_TOLERANCE = Decimal("1e-9")


def _dec(value: object) -> Decimal | None:
    try:
        return None if value is None else Decimal(str(value))
    except InvalidOperation:
        return None


def _operand_number(op: dict) -> Decimal | None:
    number = _dec(op.get("number"))
    if number is not None:
        return number
    parsed = parse_amount(op.get("original") or "") if op.get("original") else None
    return parsed[0] if parsed else None


def recompute(record: dict) -> tuple[Decimal | None, str | None]:
    """The result a recorded operation must have, from its recorded operands
    alone (Decimal throughout, as the table engine computes it). ``(None, why)``
    when the record cannot be recomputed."""
    op = record.get("operation")
    operands = record.get("operands") or []
    if op in ("count", "filter"):
        return Decimal(len(record.get("row_ids") or [])), None
    if op in ("lookup", "compare"):
        if op == "lookup":
            return None, "a lookup has no computed number"
    values = [_operand_number(o) for o in operands]
    if any(v is None for v in values) or not values:
        return None, "an operand has no numeric value"
    if op == "sum":
        return sum(values, Decimal(0)), None
    if op == "average":
        return sum(values, Decimal(0)) / len(values), None
    if op == "min":
        return min(values), None
    if op == "max":
        return max(values), None
    if op in ("difference", "compare"):
        left = [_operand_number(o) for o in operands if o.get("role") == "left"]
        right = [_operand_number(o) for o in operands if o.get("role") == "right"]
        if len(left) != 1 or len(right) != 1 or left[0] is None or right[0] is None:
            return None, "the two sides could not be read"
        return left[0] - right[0], None
    return None, f"unsupported operation {op!r}"


def recorded_matches_operands(record: dict) -> tuple[bool, str]:
    """True when the recorded result follows from the recorded operands."""
    op = record.get("operation")
    if op == "lookup":
        return True, ""
    expected, why = recompute(record)
    if expected is None:
        return False, why or "cannot recompute"
    if op == "compare":
        wanted = "equal" if expected == 0 else ("greater" if expected > 0 else "less")
        return record.get("relation") == wanted, f"relation {record.get('relation')!r}, recomputed {wanted!r}"
    recorded = _dec(record.get("result"))
    if recorded is None:
        return False, "no recorded result"
    if abs(recorded - expected) > _TOLERANCE * max(Decimal(1), abs(expected)):
        return False, f"recorded {recorded}, recomputed {expected}"
    shown = _dec(record.get("rounded"))
    if shown is not None:
        places = max(0, -shown.as_tuple().exponent)
        if expected.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) != shown:
            return False, f"rounded {shown}, recomputed {expected}"
    return True, ""


def _allowed_numbers(record: dict) -> set[Decimal]:
    allowed: set[Decimal] = set()
    for key in ("result", "rounded"):
        d = _dec(record.get(key))
        if d is not None:
            allowed.update({d, abs(d)})
    for op in record.get("operands") or []:
        d = _operand_number(op)
        if d is not None:
            allowed.add(d)
    allowed.add(Decimal(len(record.get("row_ids") or [])))
    allowed.add(Decimal(len(record.get("operands") or [])))
    for f in record.get("filters") or []:
        for m in parse_numbers(str(f.get("value", ""))):
            allowed.add(m.value)
    return allowed


def check_calculation(claim: Claim, record: dict) -> Finding | None:
    """A claim of an E3 table answer, re-checked against its own record."""
    mentions = parse_numbers(mask_dates(claim.text))
    if not mentions:
        return None
    if record.get("status") not in (None, "answered"):
        return Finding(Verdict.INSUFFICIENT, "the calculation was not completed", blocking=True)
    ok, why = recorded_matches_operands(record)
    if not ok:
        return Finding(Verdict.CONTRADICTED, f"recorded result does not follow from its operands ({why})",
                       provenance=Provenance.COMPUTED)
    allowed = _allowed_numbers(record)
    stray = [m for m in mentions if m.value not in allowed]
    if stray:
        return Finding(Verdict.CONTRADICTED,
                       f"claim says {_show(stray[0])} but the recorded calculation has "
                       f"{record.get('rounded') or record.get('result')}", provenance=Provenance.COMPUTED)
    unit = str(record.get("unit") or "")
    for m in mentions:
        if m.currency and unit and m.currency not in unit and not (m.currency == "$" and unit[:3] in DOLLARS):
            return Finding(Verdict.CONTRADICTED, f"claim states {m.currency} but the calculation unit is {unit}",
                           provenance=Provenance.COMPUTED)
        if m.percent and unit and "%" not in unit:
            return Finding(Verdict.CONTRADICTED, f"claim states a percentage but the calculation unit is {unit}",
                           provenance=Provenance.COMPUTED)
    if record.get("verification") not in (None, "verified"):
        return Finding(Verdict.INSUFFICIENT,
                       f"calculation recomputes, but it was not checked against the page ({record.get('verification')})",
                       provenance=Provenance.COMPUTED, grounded=True)
    return Finding(Verdict.SUPPORTED, "recomputed from the recorded operation and operands",
                   provenance=Provenance.COMPUTED)
