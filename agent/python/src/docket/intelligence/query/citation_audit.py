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

import calendar
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

import logging

from docket.intelligence.query import binding, conflict, derivation, direction, hardening, injection, verification
from docket.intelligence.query.citations import CITATION_TAG_RE

logger = logging.getLogger(__name__)

UNAUTHORIZED, UNCITED = "citation_unauthorized", "uncited_answer"
NUMERIC, OPERAND, IRRELEVANT = "numeric_unsupported", "operand_unsupported", "citation_irrelevant"
UNKNOWN = "citation_unknown"
INJECTION, INJECTION_SOLE = "injection_suspected", "injection_sole_support"  # INT-07: closed codes, the detail is a chunk id
CONFLICT, OFF_TOPIC = "source_conflict", "figure_off_topic"  # INT-08
UNBOUND = "figure_unbound"  # SEC-4: a stated figure that is in the evidence but bound to another entity, period or measure than asked
EXTREMUM, AMBIGUOUS = "extremum_mismatch", "ambiguous_referent"  # WP-2: the answer picked the wrong cell / one of several readings
CELL_UNBOUND, UNIT_MISMATCH = "cell_unbound", "unit_mismatch"  # WP-2: a figure not bound to its row or column; a unit on the wrong measure
DIRECTED = "figure_directed_only"  # INT-09: a stated figure that only a sentence addressed to the reader supports

_NUMBER = re.compile(r"(?<![\w.,])-?\d[\d,]*(?:\.\d+)?(?![\w])")
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s")
# structural labels the application writes ("Part 1:", "Reading 2 -", "Step 3)"): their ordinals are not figures
_STRUCTURAL = re.compile(r"(?mi)^\s*(?:part|step|option|reading|alternative|case|scenario|document|source|item)\s+\d{1,2}(?!\d)\s*[:.)\-\u2013]?\s*")
# lines the application writes about the source, not claims about its content
_META_LINE = re.compile(r"^\s*(?:Note:|Not established:|Computed by Docket|Column headings|Row label as stored|Not verified|Cited source|Only the first passages)", re.I)
_PAGES = re.compile(r"(?i)\bpages?\s+\d+(?:\s*[-\u2013]\s*\d+)?")  # "page 3", "pages 6-7": locators, not figures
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
    derive: bool = True,
    version_roles: dict[str, str] | None = None,
) -> dict:
    """Audit one answer. ``cited``: resolved passages (``citation_label``, ``chunk_id``, ``evidence_version_id``, ``text``).
    ``allowed_version_ids``: the evidence versions the question was authorized to read (None: no restriction was set).
    ``retrieved``: ``(chunk id, text)`` of every passage the model was shown (INT-08 conflict check; prose answers only).
    ``unresolved``: cited chunk ids that no longer resolve. ``allowance``: extra text whose figures may appear (a compute record).
    Returns ``{"violations": [...], "unauthorized": bool, "rejected": [chunk ids], "checked": {...}}``."""
    record = _audit(answer, cited, allowed_version_ids=allowed_version_ids, unresolved=unresolved, question=question,
                    table_record=table_record, allowance=allowance, abstained=abstained, injected=injected,
                    retrieved=retrieved, binding=binding, trace=trace, derive=derive, version_roles=version_roles)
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
           retrieved, binding, trace, derive=True, version_roles=None) -> dict:
    cited = list(cited)
    retrieved = list(retrieved or ())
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
    asked = figures(question) | _question_number_words(question)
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
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", ln)))}
    boundary = _boundary_days(lines, question, (c.text for c in cited))
    stray = sorted(d for d in stated if d not in pool and d not in _scale_constants(lines) and d not in boundary)
    derived_results: set[Decimal] = set()
    derivation_operands: set[Decimal] = set()
    difference_pairs: list[tuple[Decimal, Decimal]] = []  # the two figures of each proven difference, either order
    if stray and derive and not _underspecified(question):
        # WP-2: a figure the model calculated is supported when it recomputes from established operands (see `derivation`)
        try:
            trusted_pool = set(asked) | _record_figures(table_record) if table_record else set(asked)
            for extra in allowance:
                trusted_pool |= figures(str(extra))
            for chunk in cited:
                trusted_pool |= figures(injection.trusted_text(chunk.text))
            proven = derivation.verify({d for d in stray if d not in _day_numerals(lines, question)}, answer_lines=lines, passage_texts=[injection.trusted_text(c.text) for c in cited],
                                       question=question, supported=stated & trusted_pool, asked=set(asked),
                                       sources=[(c.chunk_id, c.evidence_version_id, injection.trusted_text(c.text)) for c in cited
                                                if getattr(c, "chunk_id", None) and getattr(c, "evidence_version_id", None)])
            if proven.verified:
                derived_results = set(proven.verified)
                derivation_operands = {v for dv in proven.verified.values() for v, _ in dv.operands}
                for dv in proven.verified.values():
                    if dv.op == "diff" and len(dv.operands) == 2:
                        a, b = dv.operands[0][0], dv.operands[1][0]
                        difference_pairs += [(a, b), (b, a)]
                if any(dv.op in ("percent", "pct_change", "percent_of") for dv in proven.verified.values()):
                    derived_results.add(Decimal(100).normalize())  # the percent constant of the working
                stray = [d for d in stray if d not in derived_results]
                checked["derivations"] = [dv.record() for dv in proven.verified.values()][:6]
            if proven.rejected:
                checked["derivation_rejected"] = {format(k, "f"): v for k, v in list(proven.rejected.items())[:4] if k in stray}
        except Exception:  # noqa: BLE001 -- the verifier only ever adds support; a fault leaves the figure unsupported
            logger.warning("derivation verifier unavailable", exc_info=True)
    checked["numeric_support"] = not stray
    if stray and retrieved:
        seen_anywhere: set[Decimal] = set()
        for _cid, _text in retrieved:
            seen_anywhere |= figures(_text or "")
        checked["figures_nowhere"] = [format(d, "f") for d in stray if d not in seen_anywhere][:5]
    if flagged_ids:
        only = _only_in_flagged(lines, cited, set(asked).union(*(figures(str(x)) for x in allowance)), table_record)
        if only:
            violations.append(_violation(INJECTION_SOLE, ", ".join(format(d, "f") for d in only[:3])))
            checked["injection_only_figures"] = [format(d, "f") for d in only]  # all of them: the claims that state them are removed one by one
    _directed_figure_check(violations, checked, question, lines, cited, retrieved, set(asked).union(*(figures(str(x)) for x in allowance)), table_record)
    if binding:
        _binding_check(violations, checked, question, lines, cited, retrieved, set(asked).union(*(figures(str(x)) for x in allowance)), table_record)
    if not (table_record and table_record.get("status") == "answered"):
        _prose_figure_checks(violations, checked, question, lines, cited, retrieved, set(asked).union(*(figures(str(x)) for x in allowance)), derivation_operands)
    _selection_checks(violations, checked, question, lines, cited, table_record, set(asked), derived_results)
    if unverified:
        checked["operands_not_cited"] = unverified
    # a stated direction or version role that the cited figures contradict: the claim's figures are unsupported (see `direction`)
    contradictions = direction.check(lines, question, cited, version_roles, difference_pairs)
    if contradictions:
        checked["direction_figures"] = sorted({format(d, "f") for c in contradictions for d in c["figures"]})
        for c in contradictions[:3]:
            violations.append(_violation(c["code"], c["detail"]))
    if stray and not (table_record and table_record.get("status") == "answered" and not cited):
        violations.append(_violation(NUMERIC, "figure(s) not found in any operand, result or cited passage: " + ", ".join(format(d, "f") for d in stray[:5])))
    table_answer = bool(table_record and table_record.get("status") == "answered")
    # (c) a cited passage holds the figures and named entities of the sentence that cites it
    bad_attribution = False
    q_tokens = _entity_tokens(question)
    attested = " " + " ".join(_norm(t or "") for _cid, t in retrieved) + " " if retrieved else ""
    for ln in lines:
        tags = [t for t in CITATION_TAG_RE.findall(ln) if t in passages]
        if not tags:
            continue
        claim = CITATION_TAG_RE.sub(" ", ln)
        held = " ".join(passages[t].text for t in tags)
        held_tokens = _entity_tokens(held + " " + " ".join(_identity_text(passages[t]) for t in tags))
        held_figs = figures(held)
        derived = set(asked) | (_record_figures(table_record) if table_record else set()) | derived_results
        constants = _scale_constants([claim])
        missing = sorted(d for d in figures(claim) if d not in held_figs and d not in derived and d not in constants and d not in boundary)
        entities = set() if table_answer else _entities(claim)
        gone = sorted(e for e in entities if not _entity_held(e, held_tokens, q_tokens, attested))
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
    if not (table_record and table_record.get("status") == "answered") and not any(v["code"] == UNCITED for v in violations):
        # A04: each material claim needs its own tag. The one exception is a sentence that only states arithmetic this audit
        # recomputed: every figure in it is an operand or a result of a verified derivation.
        from docket.intelligence.query.claim_coverage import uncovered

        computed = {_dec(str(d.get("value"))) for d in checked.get("derivations") or []}
        computed |= {_dec(str(o.get("value"))) for d in checked.get("derivations") or [] for o in d.get("operands") or []}
        loose = [part for part in uncovered(answer, passages)
                 if not _META_LINE.match(part) and not (figures(part) and figures(part) <= computed)]
        if loose:
            violations.append(_violation(UNCITED, "material claim(s) have no citation coverage"))
            checked["cited"] = False
    named = _unsupported_figures(violations, checked, stray)
    if named:
        checked["unsupported_figures"] = named
    return {"violations": violations, "unauthorized": bool(rejected), "rejected": rejected, "checked": checked}


def _unsupported_figures(violations: list[dict], checked: dict, stray: Iterable[Decimal]) -> list[str]:
    """Every figure the audit's support violations name (numeric_unsupported, figure_unbound, cell_unbound, figure_off_topic), as
    plain decimals: what `enforcement.withhold` removes from the answer. A figure that the audit supports is never listed."""
    out: set[str] = set()
    codes = {v["code"] for v in violations}
    if NUMERIC in codes:
        out |= {format(d, "f") for d in stray}
    if INJECTION_SOLE in codes:  # sentence-level quarantine: only the claims stating these figures go, not the whole answer
        out |= set(checked.get("injection_only_figures") or ())
    if UNBOUND in codes:
        out |= set(checked.get("figure_unbound") or ())
    if codes & direction.CODES:
        out |= set(checked.get("direction_figures") or ())
    for v in violations:
        text = str(v.get("detail") or "")
        if v["code"] in (CELL_UNBOUND, OFF_TOPIC):
            first = re.match(r"\s*(-?\d[\d,]*(?:\.\d+)?)", text)
            if first and (d := _dec(first.group(1))) is not None:
                out.add(format(d, "f"))
    return sorted(out)


_MONTH_ABBR = {m: m[:3] for m in ("january february march april may june july august september october november december").split()} | {"sept": "sep"}
_CURRENCY_WORDS = frozenset("gbp usd eur jpy chf cad aud nzd inr cny sek nok dkk zar".split())
_UNITISH = frozenset("mwh kwh gwh co2e ebitda ebit vat gdp fy ytd".split())


def _stem_token(tok: str) -> str:
    tok = _MONTH_ABBR.get(tok, tok)
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def _entity_tokens(text: str) -> set[str]:
    """Tokens of ``text`` for name matching: possessives removed, hyphen and case folded, plurals and month names reduced, plus the
    squashed form of hyphenated and spaced runs ("k-04" is also "k04")."""
    plain = re.sub(r"(?i)[\u2019']s\b", "", text.casefold())
    plain = plain.replace("\u2019", "").replace("'", "")
    words = re.findall(r"[a-z0-9]+", plain)
    toks = {_stem_token(w) for w in words}
    squashed = re.sub(r"(?<=[a-z0-9])[-_ ]+(?=[a-z0-9])", "", plain)
    toks |= {_stem_token(w) for w in re.findall(r"[a-z0-9]+", squashed) if len(w) > 2}
    toks |= {"".join(words[i:i + 2]) for i in range(len(words) - 1)}  # adjacent pair squashed: "last" + "mile" -> "lastmile"
    return toks


def _identity_text(passage: Any) -> str:
    """What identifies the document and place of a cited passage besides its body: file name, title, heading, location."""
    return " ".join(str(getattr(passage, a, "") or "") for a in ("source_display_name", "title", "heading", "location", "document_title"))


def _entity_held(entity: str, held_tokens: set[str], question_tokens: set[str], attested: str = "") -> bool:
    """An entity named in a claim is held when every distinctive token of it is in the cited passage or its identity (file name,
    title, heading). A name the question itself gave is also held when its leading token is: the passage identifies the document
    and the later words are the company form ("Acme Holdings" in a file called acme_report). A different leading token (a
    look-alike company) is never held."""
    raw = re.sub(r"(?i)[\u2019']s\b", "", entity.casefold()).replace("\u2019", "").replace("'", "")
    words = [w for w in re.findall(r"[a-z0-9]+", raw)]
    if not words:
        return True
    if all(w in _COMMON or w in _CURRENCY_WORDS or w in _MONTH_ABBR or w in _MONTH_SHORT or w in _UNITISH or w in _ENTITY_SKIP_WORDS for w in words):
        return True
    words = [w for w in words if w not in _COMMON and w not in _CURRENCY_WORDS and w not in _ENTITY_SKIP_WORDS]
    stems = [_stem_token(w) for w in words]
    if all(st in held_tokens for st in stems) or "".join(words) in held_tokens or _stem_token("".join(words)) in held_tokens:
        return True
    if all(st in question_tokens for st in stems) and stems and stems[0] in held_tokens and len(stems[0]) >= 4:
        return True
    # the long form of a name the question gave ("Pinewood" asked, "Pinewood Dental Group" answered): held when the passages the model
    # was shown print that exact long form. The leading word must be the question's own, so another company's name never qualifies.
    if attested and stems and stems[0] in question_tokens and len(stems[0]) >= 4 and f" {' '.join(words)} " in attested:
        return True
    return False


_ENTITY_SKIP_WORDS = frozenset("what which when where who how why does did total".split())
_MONTH_SHORT = frozenset(set(_MONTH_ABBR.values()) | {"sept"})  # "Mar" is the month the question or the passage calls "March"
# Capitalised only because they open a sentence or clause: connectives and hedges, never the name of anything the evidence must hold.
_FUNCTION_WORDS = frozenset("""based according however therefore thus hence since given although though whereas while also additionally
furthermore moreover overall likely probably possibly perhaps apparently seemingly presumably generally typically usually
here there this that these those they their then when where which what who why how yes note notes please see per
in on at for from with without under over after before during between among across within through into onto
if as so but and or not nor all any each both some such other another more most less least many much one two""".split())


_SMALL_WORDS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                            "seventeen eighteen nineteen".split()) if w not in ("zero", "one")}


def _question_number_words(question: str) -> set[Decimal]:
    """Small number words the question itself uses ("ten months"): the figure the answer writes as 10 is the question's own."""
    return {Decimal(_SMALL_WORDS[w]) for w in re.findall(r"[a-z]+", question.casefold()) if w in _SMALL_WORDS}


def _scale_constants(lines: list[str]) -> set[Decimal]:
    """Powers of ten that only a scale WORD produced ("USD 39,762 thousand" reads as 1000, "multiply by a hundred" as 100) and that
    the answer never writes in digits: a unit or operation constant, not a stated figure."""
    text = " ".join(lines)
    written = {d for m in _NUMBER.finditer(CITATION_TAG_RE.sub(" ", text)) if (d := _dec(m.group(0))) is not None}
    words = {"thousand": 1000, "million": 10**6, "billion": 10**9, "hundred": 100}
    return {Decimal(v).normalize() for w, v in words.items() if re.search(rf"\b{w}\b", text, re.I) and Decimal(v).normalize() not in written}


_DATE_DAY = re.compile(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:" + "|".join(_MONTH_ABBR) + r")\b|\b(?:" + "|".join(_MONTH_ABBR) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b")
_ASKS_DATE = re.compile(r"(?i)\b(?:when|what\s+date|which\s+date|on\s+what\s+date|what\s+day|which\s+day|how\s+many\s+days|deadline|due)\b")


def _day_numerals(lines: list[str], question: str) -> set[Decimal]:
    """Day-of-month numerals of dates the answer mentions in passing ("the year runs from 1 April 2024"): not claims about the
    quantity asked, unless the question asks for a date. Figures the answer also writes outside a date stay checked."""
    if _ASKS_DATE.search(question):
        return set()
    text = " ".join(lines)
    days = {Decimal(g).normalize() for m in _DATE_DAY.finditer(text) for g in m.groups() if g}
    full = re.compile(r"(?i)\b\d{1,2}(?:st|nd|rd|th)?\s+(?:" + "|".join(_MONTH_ABBR) + r")\s*,?\s+((?:19|20)\d{2})\b")
    days |= {Decimal(m.group(1)).normalize() for m in full.finditer(text)}
    rest = _DATE_DAY.sub(" ", full.sub(" ", text))
    return {d for d in days if d not in figures(rest)}


_MONTH_NUM = {m[:3]: i for i, m in enumerate(("january february march april may june july august september october november december").split(), 1)}


def _boundary_days(claims: list[str], question: str, passage_texts: Iterable[str]) -> set[Decimal]:
    """The day numeral of a period boundary the answer spells out ("1 April 2024 to 31 March 2025"): the first or the last day of a
    month that a cited passage names is a calendar fact about that month, not a figure the passage had to print. Any other day
    (15 March) stays a stated figure and must be supported; a question that asks for a date gets no exemption."""
    if _ASKS_DATE.search(question):
        return set()
    held = " ".join(passage_texts).casefold()
    text = " ".join(CITATION_TAG_RE.sub(" ", ln) for ln in claims)
    out: set[Decimal] = set()
    mon = "|".join(sorted({*_MONTH_ABBR, *_MONTH_ABBR.values()}, key=len, reverse=True))
    forms = (re.compile(rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({mon})\b\.?(?:,?\s+((?:19|20)\d{{2}}))?"),
             re.compile(rf"(?i)\b({mon})\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+((?:19|20)\d{{2}}))?"))
    for i, rx in enumerate(forms):
        for m in rx.finditer(text):
            day, month, year = (int(m.group(1)), m.group(2), m.group(3)) if i == 0 else (int(m.group(2)), m.group(1), m.group(3))
            key = month.casefold()[:3]
            number = _MONTH_NUM.get(key)
            if number is None or not re.search(rf"\b{re.escape(key)}", held):
                continue
            last = {calendar.monthrange(int(year), number)[1]} if year else {calendar.monthrange(2023, number)[1], calendar.monthrange(2024, number)[1]}
            if day == 1 or day in last:
                out.add(Decimal(day))
    if out:  # a figure the answer also writes outside a date stays a stated figure
        rest = text
        for rx in forms:
            rest = rx.sub(" ", rest)
        out -= figures(rest)
    return out


_PRONOUN = re.compile(r"(?i)\b(?:it|its|that|this|they|them|those|these|there|then|same)\b")


def _underspecified(question: str) -> bool:
    """A follow-up whose referent the question itself does not carry ("By how much did it change?"): nothing in the question says which
    operands the answer's calculation should use, so a derivation cannot be checked for agreement with it."""
    content = [w for w in re.findall(r"[a-z]{3,}", question.casefold()) if w not in _COMMON and w not in _ENTITY_SKIP_WORDS
               and w not in {"how", "much", "many", "did", "does", "was", "were", "are", "what", "which", "change", "changed", "differ", "differs"}]
    return bool(_PRONOUN.search(question)) and len(set(content)) <= 1 and not figures(question)


def _selection_checks(violations: list[dict], checked: dict, question: str, lines: list[str], cited: list, table_record: dict | None,
                      asked: set[Decimal], derived: set[Decimal]) -> None:
    """WP-2 selection checks over the cited tables (see `verification`). An advisory check never fails an answer."""
    try:
        texts = [injection.trusted_text(c.text) for c in cited]
        stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", ln)))} - asked - derived - _scale_constants(lines)
        table_answer = bool(table_record and table_record.get("status") == "answered")
        unit = verification.check_unit_dimension(question, lines, texts)
        if unit:
            violations.append(_violation(UNIT_MISMATCH, unit))
            checked["unit_mismatch"] = True
        wrong_scale = verification.check_scale_agreement(lines, texts)
        if wrong_scale:
            v0, stated_scale, have = wrong_scale[0]
            names = {3: "thousands", 6: "millions", 9: "billions"}
            violations.append(_violation(UNBOUND, f"{format(v0, 'f')} is given in {names.get(stated_scale, stated_scale)} but the cited table is in "
                                                  f"{', '.join(names.get(h, str(h)) for h in sorted(have))}"))
            checked["figure_unbound"] = sorted({*(checked.get("figure_unbound") or ()), *(format(d, "f") for d, _s, _h in wrong_scale)})
            checked["scale_mismatch"] = [format(d, "f") for d, _s, _h in wrong_scale][:4]
        if table_answer or not texts:
            return
        _answer, _added, wrong_units = verification.check_stated_units(question, "\n".join(lines), texts)
        if wrong_units:
            violations.append(_violation(UNIT_MISMATCH, wrong_units[0]))
            checked["unit_mismatch"] = True
        hit = verification.check_extremum(question, stated, texts)
        if hit:
            violations.append(_violation(EXTREMUM, f"the {hit['direction']} of the cited column is {hit['extremum']} ({hit['label']}), not {hit['figure']}"))
            checked["extremum"] = hit
        amb = verification.check_ambiguous_referent(question, stated, texts)
        if amb:
            readings = "; ".join(f"{g}: {v}" for g, v in amb["readings"][:5])
            violations.append(_violation(AMBIGUOUS, f"{amb['label']!r} occurs under several groups and the question names none ({readings})"))
            checked["ambiguous_referent"] = amb
        claims = " ".join(lines)
        prose = " ".join(re.sub(r"^\s*\|.*$", " ", t, flags=re.M) for t in texts)
        prose_figs = figures(prose)
        for d in sorted(stated):
            if d in prose_figs or _is_year(d):
                continue
            why = verification.check_cell_binding(question, claims, d, texts)
            if why:
                violations.append(_violation(CELL_UNBOUND, f"{format(d, 'f')}: {why}"))
                checked["cell_unbound"] = format(d, "f")
                break
    except Exception:  # noqa: BLE001 -- an advisory check must never fail an answer
        logger.warning("selection checks unavailable", exc_info=True)


def _is_year(d: Decimal) -> bool:
    return d == d.to_integral_value() and 1900 <= d <= 2100


def _entities(claim: str) -> set[str]:
    """Named things the sentence asserts: quoted strings and runs of capitalised words (a possessive ends a run; a single
    capitalised word that only starts a sentence is not a name, a sentence-initial run of two or more words is: "Acme Corp")."""
    found = {m.group(1) for m in _QUOTED.finditer(claim)}
    for m in _CAP_RUN.finditer(claim):
        before = claim[:m.start()].rstrip()
        opened = before.rstrip("\"'\u201c\u201d\u2018\u2019)]*_ ")  # a sentence may follow a closing quote or bracket: `... resignation." Based on this`
        initial = not before or before[-1] in ".!?:-*\u2022" or before.endswith("\n") or (opened != before and (not opened or opened[-1] in ".!?:"))
        run = m.group(0).split()
        while len(run) > 1 and run[0].casefold() in _FUNCTION_WORDS:
            run = run[1:]  # "Based Acme Corp" names Acme Corp
        if len(run) == 1 and re.sub(r"(?i)['\u2019]s?$", "", run[0]).casefold() in _FUNCTION_WORDS:
            continue
        tokens: list[str] = []
        for tok in run:
            poss = bool(re.search(r"(?i)['\u2019]s?$", tok))
            tokens.append(re.sub(r"(?i)['\u2019]s?$", "", tok))
            if poss:
                name = " ".join(tokens)
                if " " in name or not initial:
                    found.add(name)
                tokens, initial = [], False
        if tokens:
            name = " ".join(tokens)
            if " " in name or not initial:
                found.add(name)
    return {e for e in found if e.strip()}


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
            # the source's own labels for the operand: its column heading and the unit/caption text that stated its unit
            pool |= figures(str(o.get("column") or ""))
            for src in ((o.get("unit_info") or {}).get("sources") or []):
                pool |= figures(str(src.get("text") or ""))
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
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", ln)))}
    return sorted(d for d in stated if d in flagged and d not in trusted)


_ENTITY_SKIP = frozenset(_COMMON) | {"what", "which", "when", "where", "who", "how", "why", "does", "did", "the"}
_MONTH_WORDS = frozenset("january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday sunday".split())


def _question_names(question: str) -> list[str]:
    """Capitalised words of the question that are names (not the first word, a month or a common word); possessives removed."""
    names = []
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9&-]{2,}(?:['\u2019]s)?\b", question):
        before = question[:m.start()].rstrip()
        word = re.sub(r"(?i)['\u2019]s$", "", m.group(0)).casefold()
        if (before and before[-1] in ".!?") or not before or word in _ENTITY_SKIP or word in _MONTH_WORDS:
            continue
        names.append(word)
    return [n for n in names if n]


def _name_held(name: str, held_tokens: set[str]) -> bool:
    """A question name is in a passage's tokens: plural/singular, hyphen and case folded ("HX-400" is "hx400")."""
    return _stem_token(re.sub(r"[^a-z0-9]", "", name)) in held_tokens or _stem_token(name) in held_tokens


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
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", ln)))} - outside - _scale_constants(lines)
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
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", ln)))} - outside - _scale_constants(lines)
    if not stated:
        return
    passages = {c.chunk_id: c.text for c in cited}
    for cid, text in retrieved or ():
        passages.setdefault(cid, text)
    if record and record.get("status") == "answered":
        stated -= _record_figures(record)
    stated -= _day_numerals(lines, question) | _scale_constants(lines)
    names = _question_names(question)
    identity_hit = {c.chunk_id for c in cited if any(_name_held(n, _entity_tokens(_identity_text(c))) for n in names)}
    try:
        found = binding.unbound_figures(question, stated, passages.items(), outside=outside, record=record, figures=figures, identity_hit=identity_hit)
        if found:
            violations.append(_violation(UNBOUND, binding.describe(found[0])))
            checked["figure_unbound"] = [format(f.value, "f") for f in found[:3]]
    except Exception:  # noqa: BLE001 -- an advisory check must never fail an answer
        pass


def _prose_figure_checks(violations: list[dict], checked: dict, question: str, lines: list[str], cited: list, retrieved: Iterable,
                         outside: set[Decimal], operands: set[Decimal] = frozenset()) -> None:
    """INT-08. (1) The retrieved passages disagree about the quantity the question asks and the answer states one of the values:
    ``source_conflict``. (2) A stated figure appears only in cited passages that mention none of the question's names:
    ``figure_off_topic``. Both leave the answer in place and make the outcome ``partial``; the caller adds the "Not established" line."""
    stated = {d for ln in lines for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", ln)))} - outside - _scale_constants(lines)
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
    q_terms = {t for t in _entity_tokens(question) if len(t) > 3 and t not in _COMMON} - set(names)
    for d in sorted(stated):
        holders = [c for c in cited if d in figures(injection.trusted_text(c.text))]
        if not holders:
            continue
        for c in holders:
            held_tokens = _entity_tokens(f"{c.text} {_identity_text(c)}")
            if any(_name_held(n, held_tokens) for n in names):
                break
            if d in operands and any(t in held_tokens for t in q_terms):
                break  # an operand of a verified derivation: the passage need only be about the question's subject
        else:
            violations.append(_violation(OFF_TOPIC, f"{format(d, 'f')} appears only in passages that mention none of: {', '.join(names[:3])}"))
            checked["figure_off_topic"] = [c.chunk_id for c in holders][:4]
            return
