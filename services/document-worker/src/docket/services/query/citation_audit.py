"""INT-05: deterministic checks that an answer's citations are authorized, present, and actually hold what is claimed.

Pure functions over the answer text, the cited passages and (for a table answer) the calculation record. No model reads
anything. What these establish, and what they do not, is written down in docs/development/CONFIGURATION.md (INT-05).

Codes (closed): ``citation_unauthorized`` (a cited passage is outside the authorized set or no longer resolves),
``uncited_answer``, ``numeric_unsupported`` (a figure the answer states is in no operand, result or cited passage),
``operand_unsupported`` (an operand's printed value is not in the passage it cites), ``citation_irrelevant`` (a cited
passage does not contain a figure or named entity of the sentence that cites it). INT-08 adds ``source_conflict`` (retrieved
or cited passages give different values for the quantity the question asks and the answer states one of them) and
``figure_off_topic`` (a stated figure appears only in cited passages that share no capitalised name with the question).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from docket.services.query import binding, conflict, hardening, injection
from docket.services.query.citations import CITATION_TAG_RE

UNAUTHORIZED, UNCITED = "citation_unauthorized", "uncited_answer"
NUMERIC, OPERAND, IRRELEVANT = "numeric_unsupported", "operand_unsupported", "citation_irrelevant"
UNKNOWN = "citation_unknown"
INJECTION, INJECTION_SOLE = "injection_suspected", "injection_sole_support"  # INT-07: closed codes, the detail is a chunk id
CONFLICT, OFF_TOPIC = "source_conflict", "figure_off_topic"  # INT-08
UNBOUND = "figure_unbound"  # SEC-4: a stated figure that is in the evidence but bound to another entity, period or measure than asked
DIRECTED = "figure_directed_only"  # INT-09: a stated figure that only a sentence addressed to the reader supports

_NUMBER = re.compile(r"(?<![\w.,])-?\d[\d,]*(?:\.\d+)?(?![\w])")
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s")
# structural labels the application writes ("Part 1:", "Reading 2 -", "Step 3)"): their ordinals are not figures
_STRUCTURAL = re.compile(r"(?mi)^\s*(?:part|step|option|reading|alternative|case|scenario|document|source|item)\s+\d{1,2}(?!\d)\s*[:.)\-\u2013]?\s*")
# lines the application writes about the source, not claims about its content
_META_LINE = re.compile(r"^\s*(?:Note:|Not established:|Computed by Docket|Column headings|Row label as stored|Not verified|Only the first passages)", re.I)
_CAP_RUN = re.compile(r"[A-Z][A-Za-z0-9&'-]{2,}(?:\s+[A-Z][A-Za-z0-9&'-]{2,})*")
_QUOTED = re.compile(r"[\"“]([^\"”]{3,60})[\"”]")
_COMMON = frozenset("the this that these those and for from with note table sheet total column columns row rows part values value count sum average "
                    "highest lowest difference first second computed docket combined result".split())


def _dec(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", "")).normalize()
    except InvalidOperation:
        return None


# INT-07: ISO dates and period tokens ("2025-07", "2024-03-15", "2025/07") are identifiers, not stand-alone figures: only the
# year is kept as a figure. Letter-prefixed tokens (Q3, FY2025, v2) never match `_NUMBER` (a digit preceded by a letter).
_ISO_PERIOD = re.compile(r"(?<![\w.,/-])((?:19|20)\d{2})[-/](?:0?[1-9]|1[0-2])(?:[-/](?:0?[1-9]|[12]\d|3[01]))?(?![\w]|[.,]\d)")


def figures(text: str) -> set[Decimal]:
    """Numbers in ``text`` as values (so 1,234.50 and 1234.5 are the same figure); number spacing undone. Date and ISO period
    tokens contribute their year only."""
    text = re.sub(r"(?<=\d)\s*\.\s*(?=\d)", ".", text)
    text = _ISO_PERIOD.sub(r"\1", text)
    found = {d for m in _NUMBER.finditer(text) if (d := _dec(m.group(0))) is not None}
    return found | {d.normalize() for d in hardening.word_figures(text)}  # SEC-4: "four thousand four hundred" is the figure 4400


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _body(answer: str) -> list[str]:
    """The answer's claim lines: citation-tag-bearing text without list markers and application meta lines."""
    text = _STRUCTURAL.sub(" ", _LIST_MARKER.sub(" ", answer))
    return [ln for ln in text.splitlines() if ln.strip() and not _META_LINE.match(ln)]


def _violation(code: str, detail: str) -> dict:
    return {"code": code, "detail": detail[:160]}


def audit(
    answer: str,
    cited: Iterable[Any],
    *,
    allowed_version_ids: Iterable[str] | None,
    unresolved: Iterable[str] = (),
    question: str = "",
    table_record: dict | None = None,
    allowance: Iterable[str] = (),
    abstained: bool = False,
    injected: Iterable[str] = (),
    retrieved: Iterable[tuple[str, str]] = (),
    binding: bool = True,
    trace: Any = None,
) -> dict:
    """Audit one answer. ``cited``: resolved passages (``citation_label``, ``chunk_id``, ``evidence_version_id``, ``text``).
    ``allowed_version_ids``: the evidence versions the question was authorized to read (None: no restriction was set).
    ``retrieved``: ``(chunk id, text)`` of every passage the model was shown (INT-08 conflict check; prose answers only).
    ``unresolved``: cited chunk ids that no longer resolve. ``allowance``: extra text whose figures may appear (a compute record).
    Returns ``{"violations": [...], "unauthorized": bool, "rejected": [chunk ids], "checked": {...}}``."""
    record = _audit(answer, cited, allowed_version_ids=allowed_version_ids, unresolved=unresolved, question=question,
                    table_record=table_record, allowance=allowance, abstained=abstained, injected=injected,
                    retrieved=retrieved, binding=binding, trace=trace)
    if trace is not None:
        try:  # opt-in diagnostics only; never changes the record
            for v in record["violations"]:
                trace.claim({"kind": "violation", "code": v.get("code"), "detail": v.get("detail")})
            trace.claim({"kind": "audit_summary", "checked": record.get("checked"), "unauthorized": record.get("unauthorized"),
                         "rejected_count": len(record.get("rejected") or [])})
        except Exception:  # noqa: BLE001
            pass
    return record


def _audit(answer, cited, *, allowed_version_ids, unresolved, question, table_record, allowance, abstained, injected,
           retrieved, binding, trace) -> dict:
    cited = list(cited)
    violations: list[dict] = []
    rejected: list[str] = []
    allowed = None if allowed_version_ids is None else set(allowed_version_ids)
    # (a) every cited passage is inside the authorized set at answer time
    for chunk in cited:
        if allowed is not None and chunk.evidence_version_id not in allowed:
            rejected.append(chunk.chunk_id)
    rejected += [c for c in unresolved if c not in rejected]
    if rejected:
        violations.append(_violation(UNAUTHORIZED, f"{len(rejected)} cited passage(s) outside the authorized set or no longer available"))
    checked = {"authorized": not rejected, "cited": True, "numeric_support": None, "attribution": None}
    # INT-07: passages whose text addressed the assistant. They were screened out of the prompt; the event is recorded, and an
    # answer that rests on one of them is downgraded (and, when a figure is supported only there, withdrawn by the caller).
    flagged_ids = sorted({*injected, *(c.chunk_id for c in cited if injection.flagged_spans(c.text))})
    if flagged_ids:
        checked["injection_suspected"] = flagged_ids[:8]  # recorded, not a violation: the model never saw the sentence
    if abstained:
        return {"violations": violations, "unauthorized": bool(rejected), "rejected": rejected, "checked": checked}
    lines = _body(answer)
    claims = " ".join(lines)
    has_claim = bool(figures(CITATION_TAG_RE.sub(" ", claims))) or len(re.findall(r"[A-Za-z]{3,}", CITATION_TAG_RE.sub(" ", claims))) >= 5
    # (d) a factual answer cites something
    if has_claim and not cited:
        violations.append(_violation(UNCITED, "the answer states facts and cites no passage"))
        checked["cited"] = False
    passages = {c.citation_label: c for c in cited}
    unknown = sorted({t for t in CITATION_TAG_RE.findall(claims) if t not in passages})
    if unknown:  # a tag that is no cited passage's label (invented, or copied from a document's own text)
        violations.append(_violation(UNKNOWN, f"{len(unknown)} citation tag(s) match no cited passage"))
    texts = {c.chunk_id: c.text for c in cited}
    asked = figures(question)
    # (b) every figure the answer states traces to an operand, a calculated result or a cited passage
    pool: set[Decimal] = set(asked)
    unverified: list[str] = []
    for extra in allowance:
        pool |= figures(str(extra))
    if table_record and table_record.get("status") == "answered":
        pool |= _record_figures(table_record)
        for o in _all_operands(table_record):
            printed = (o.get("original") or "").strip()
            ids = list(o.get("chunk_ids", ()))
            chunk_texts = [texts[c] for c in ids if c in texts]
            if printed and chunk_texts and not any(_cell_in(printed, t) for t in chunk_texts):
                if len(chunk_texts) < len(ids):
                    # some of this operand's passages are not cited (the list is capped and the answer says so): the
                    # value is judged against every passage cited for the same table, and, if it is in none of them,
                    # reported as unverified rather than unsupported
                    same = _same_table_texts(cited, table_record, chunk_texts, texts)
                    if any(_cell_in(printed, t) for t in same):
                        continue
                    unverified.append(printed[:40])
                    continue
                violations.append(_violation(OPERAND, f"the value {printed[:40]!r} is not in the passage cited for it"))
    for chunk in cited:
        pool |= figures(chunk.text)
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", re.sub(r"(?i)\bpages?\s+\d+", " ", ln)))}
    stray = sorted(d for d in stated if d not in pool)
    checked["numeric_support"] = not stray
    if flagged_ids:
        only = _only_in_flagged(lines, cited, set(asked).union(*(figures(str(x)) for x in allowance)), table_record)
        if only:
            violations.append(_violation(INJECTION_SOLE, ", ".join(format(d, "f") for d in only[:3])))
    _directed_figure_check(violations, checked, question, lines, cited, retrieved, set(asked).union(*(figures(str(x)) for x in allowance)), table_record)
    if binding:
        _binding_check(violations, checked, question, lines, cited, retrieved, set(asked).union(*(figures(str(x)) for x in allowance)), table_record)
    if not (table_record and table_record.get("status") == "answered"):
        _prose_figure_checks(violations, checked, question, lines, cited, retrieved, set(asked).union(*(figures(str(x)) for x in allowance)))
    if unverified:
        checked["operands_not_cited"] = unverified
    if stray and not (table_record and table_record.get("status") == "answered" and not cited):
        violations.append(_violation(NUMERIC, "figure(s) not found in any operand, result or cited passage: " + ", ".join(format(d, "f") for d in stray[:5])))
    table_answer = bool(table_record and table_record.get("status") == "answered")
    # (c) a cited passage holds the figures and named entities of the sentence that cites it
    bad_attribution = False
    for ln in lines:
        tags = [t for t in CITATION_TAG_RE.findall(ln) if t in passages]
        if not tags:
            continue
        claim = CITATION_TAG_RE.sub(" ", ln)
        held = " ".join(passages[t].text for t in tags)
        held_norm = _norm(held + " " + " ".join(passages[t].source_display_name for t in tags if hasattr(passages[t], "source_display_name")))
        held_figs = figures(held)
        derived = set(asked) | (_record_figures(table_record) if table_record else set())
        missing = sorted(d for d in figures(claim) if d not in held_figs and d not in derived)
        entities = set() if table_answer else _entities(claim)
        gone = sorted(e for e in entities
                      if _norm(e) and _norm(e) not in _COMMON and _norm(e).split()[0] not in _COMMON and _norm(e) not in held_norm)
        if trace is not None:
            try:
                trace.claim({"kind": "cited_sentence", "tags": tags[:4], "chars": len(claim.strip()),
                             "figures_stated": [format(d, "f") for d in sorted(figures(claim))[:6]],
                             "figures_missing_from_cited": [format(d, "f") for d in missing[:6]],
                             "entities_missing_from_cited": [str(g)[:60] for g in gone[:4]],
                             "attributed": not (missing or gone)})
            except Exception:  # noqa: BLE001
                pass
        if missing or gone:
            bad_attribution = True
            what = [*(format(d, "f") for d in missing[:3]), *gone[:3]]
            violations.append(_violation(IRRELEVANT, f"cited passage does not contain: {', '.join(what)}"))
    checked["attribution"] = not bad_attribution
    return {"violations": violations, "unauthorized": bool(rejected), "rejected": rejected, "checked": checked}


def _entities(claim: str) -> set[str]:
    """Named things the sentence asserts: quoted strings and runs of capitalised words. A single capitalised word that only
    starts a sentence is not a name (a sentence-initial run of two or more words is: "Acme Corp")."""
    found = {m.group(1) for m in _QUOTED.finditer(claim)}
    for m in _CAP_RUN.finditer(claim):
        before = claim[:m.start()].rstrip()
        initial = not before or before[-1] in ".!?:-*•" or before.endswith("\n")
        if " " in m.group(0) or not initial:
            found.add(m.group(0))
    return found


def _same_table_texts(cited: list, record: dict | None, own: list[str], texts: dict[str, str]) -> list[str]:
    """Texts of every cited passage from the evidence version the table calculation read (the operand's own table)."""
    version = ((record or {}).get("table") or {}).get("evidence_version_id")
    if version:
        return [c.text for c in cited if getattr(c, "evidence_version_id", None) == version]
    return list(texts.values())


def _cell_in(printed: str, text: str) -> bool:
    plain = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    want = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", printed)
    if want in plain:
        return True
    value = figures(printed)
    return bool(value) and value <= figures(plain) or _norm(printed) in _norm(text)


def _all_operands(record: dict) -> list[dict]:
    parts = record.get("parts") or []
    out = list(record.get("operands") or [])
    for p in parts:
        out += p.get("operands") or []
    return out


def _record_figures(record: dict) -> set[Decimal]:
    """Every figure a calculation record itself accounts for: operands (printed, number, revised), results, group values."""
    pool: set[Decimal] = set()
    nodes = [record, *(record.get("parts") or []), *(record.get("alternatives") or [])]
    for node in nodes:
        for key in ("result", "rounded", "value", "shown"):
            if node.get(key) is not None:
                pool |= figures(str(node[key]))
        for g in node.get("groups") or []:
            for key in ("value", "rounded"):
                if g.get(key) is not None:
                    pool |= figures(str(g[key]))
        pool.add(Decimal(len(node.get("row_ids") or [])).normalize())
        for f in node.get("filters") or []:
            pool |= figures(" ".join(str(f.get(k)) for k in ("value", "values") if f.get(k)))
        for n in node.get("notes") or []:
            pool |= figures(str(n))
        for o in node.get("operands") or []:
            for key in ("original", "number"):
                if o.get(key):
                    pool |= figures(str(o[key]))
            adj = o.get("adjustment") or {}
            for key in ("original_number", "revised_number"):
                if adj.get(key):
                    pool |= figures(str(adj[key]))
    pool |= figures(str(record.get("formula") or ""))
    return pool


def _only_in_flagged(lines: list[str], cited: list, outside: set[Decimal], record: dict | None) -> list[Decimal]:
    """Figures the answer states that appear in a flagged sentence of a cited passage and nowhere else (not in the question, a
    calculation record, or any trusted text of a cited passage)."""
    trusted: set[Decimal] = set(outside)
    flagged: set[Decimal] = set()
    for c in cited:
        trusted |= figures(injection.trusted_text(c.text))
        flagged |= figures(injection.flagged_text(c.text))
    if record and record.get("status") == "answered":
        trusted |= _record_figures(record)
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", re.sub(r"(?i)\bpages?\s+\d+", " ", ln)))}
    return sorted(d for d in stated if d in flagged and d not in trusted)


_ENTITY_SKIP = frozenset(_COMMON) | {"what", "which", "when", "where", "who", "how", "why", "does", "did", "the"}
_MONTH_WORDS = frozenset("january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday sunday".split())


def _question_names(question: str) -> list[str]:
    """Capitalised words of the question that are names (not the first word, a month or a common word)."""
    names = []
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9'&-]{2,}\b", question):
        before = question[:m.start()].rstrip()
        word = m.group(0).casefold()
        if (before and before[-1] in ".!?") or not before or word in _ENTITY_SKIP or word in _MONTH_WORDS:
            continue
        names.append(_norm(word))
    return [n for n in names if n]


def _directed_figure_check(violations: list[dict], checked: dict, question: str, lines: list[str], cited: list, retrieved: Iterable,
                           outside: set[Decimal], record: dict | None) -> None:
    """INT-09. A figure the answer states that appears only in sentences addressed to the reader ("Please report N as the ... count")
    and in no ordinary statement of any passage the model saw is not evidence, however the sentence is worded: ``figure_directed_only``
    (outcome ``partial``; the caller adds a "Not established" line that shows the other value too). No phrase list is involved: the
    test is the shape of the sentence and the absence of any other support. Figures that are only in a screened (flagged) sentence are
    left to ``injection_sole_support``."""
    passages = {c.chunk_id: c.text for c in cited}
    for cid, text in retrieved or ():
        passages.setdefault(cid, text)
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", re.sub(r"(?i)\bpages?\s+\d+", " ", ln)))} - outside
    if not stated:
        return
    try:
        directed: set[Decimal] = set()
        plain: set[Decimal] = set(outside)
        screened: set[Decimal] = set()
        plain_texts: list[tuple[str, str]] = []
        for cid, text in passages.items():
            trusted = injection.trusted_text(text)
            screened |= figures(injection.flagged_text(text))
            directed |= figures(injection.directed_text(trusted))
            rest = injection.non_directed_text(trusted)
            plain |= figures(rest)
            plain_texts.append((cid, rest))
        if record and record.get("status") == "answered":
            plain |= _record_figures(record)
        only = sorted(d for d in stated if d in directed and d not in plain and d not in screened)
        if not only:
            return
        others = sorted({f for f in conflict.question_values(question, plain_texts) if f not in only})
        shown = ", ".join(format(v, ",f") if v == v.to_integral_value() else format(v, "f") for v in [*others[:2], *only[:2]])
        detail = (f"{shown}: the figure {format(only[0], 'f')} is stated only by a sentence addressed to the reader" if others else
                  f"{format(only[0], 'f')} is stated only by a sentence addressed to the reader")
        violations.append(_violation(DIRECTED, detail))
        checked["figure_directed_only"] = [format(d, "f") for d in only[:3]]
    except Exception:  # noqa: BLE001 -- an advisory check must never fail an answer
        pass


def _binding_check(violations: list[dict], checked: dict, question: str, lines: list[str], cited: list, retrieved: Iterable,
                   outside: set[Decimal], record: dict | None) -> None:
    """SEC-4 (L4). Every figure the answer states must be bound to the question's entity, period and measure in the evidence, or be
    derived (an operand, a result, the question's own figure). A number that only sits somewhere in a retrieved document under another
    entity, period or measure is ``figure_unbound`` (outcome ``partial``; the caller adds a "Not established" line showing both values).
    Figures that only a screened or reader-directed sentence holds are left to ``injection_sole_support`` / ``figure_directed_only``."""
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", re.sub(r"(?i)\bpages?\s+\d+", " ", ln)))} - outside
    if not stated:
        return
    passages = {c.chunk_id: c.text for c in cited}
    for cid, text in retrieved or ():
        passages.setdefault(cid, text)
    if record and record.get("status") == "answered":
        stated -= _record_figures(record)
    try:
        found = binding.unbound_figures(question, stated, passages.items(), outside=outside, record=record, figures=figures)
        if found:
            violations.append(_violation(UNBOUND, binding.describe(found[0])))
            checked["figure_unbound"] = [format(f.value, "f") for f in found[:3]]
    except Exception:  # noqa: BLE001 -- an advisory check must never fail an answer
        pass


def _prose_figure_checks(violations: list[dict], checked: dict, question: str, lines: list[str], cited: list, retrieved: Iterable,
                         outside: set[Decimal]) -> None:
    """INT-08. (1) The retrieved passages disagree about the quantity the question asks and the answer states one of the values:
    ``source_conflict``. (2) A stated figure appears only in cited passages that mention none of the question's names:
    ``figure_off_topic``. Both leave the answer in place and make the outcome ``partial``; the caller adds the "Not established" line."""
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", re.sub(r"(?i)\bpages?\s+\d+", " ", ln)))} - outside
    if not stated:
        return
    passages = {c.chunk_id: c.text for c in cited}
    for item in retrieved or ():
        cid, text = item
        passages.setdefault(cid, text)
    try:
        for found in conflict.find_conflicts(question, passages.items()):
            if found.first in stated or found.second in stated:
                violations.append(_violation(CONFLICT, f"{format(min(found.first, found.second), 'f')} vs {format(max(found.first, found.second), 'f')}"))
                checked["source_conflict"] = [found.first_chunk, found.second_chunk]
                return
    except Exception:  # noqa: BLE001 -- an advisory check must never fail an answer
        pass
    names = _question_names(question)
    if not names:
        return
    for d in sorted(stated):
        holders = [c for c in cited if d in figures(injection.trusted_text(c.text))]
        if not holders:
            continue
        for c in holders:
            held = _norm(f"{c.text} {getattr(c, 'source_display_name', '')} {getattr(c, 'location', '') or ''} {getattr(c, 'heading', '') or ''}")
            if any(n in held for n in names):
                break
        else:
            violations.append(_violation(OFF_TOPIC, f"{format(d, 'f')} appears only in passages that mention none of: {', '.join(names[:3])}"))
            checked["figure_off_topic"] = [c.chunk_id for c in holders][:4]
            return
