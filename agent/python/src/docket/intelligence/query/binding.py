"""SEC layers L2 and L4: typed facts, and the rule that a figure must be bound to the question's entity, period and measure.

A number that merely appears somewhere in a retrieved document is not support for an answer. The answer audit (`citation_audit`)
already checks that a stated figure is present in a cited passage; this module checks what the figure is *about*.

``Fact`` is the typed record (entity, measure, period, unit, value, provenance). Prose facts come from `conflict._facts` (the clause
test that the conflict check already uses: the clause carries the question's content words and names, one figure, and the
period the question names); table facts come from the table engine's own calculation record (its operands), so the table
route's figures are typed by the engine and nothing is re-extracted. Nothing here builds a new extraction engine.

``unbound_figures`` returns the stated figures that are present in the evidence but never bound to what was asked:

* ``other_entity``: every clause that holds the figure names something else and none of the question's names;
* ``other_period``: every clause that holds it states a period, and none the question names;
* ``other_measure``: the evidence does hold facts about the question's quantity, the answer's figure is not one of them, and
  none of the clauses that hold it is a table row or a calculation the engine accounts for.

It is conservative: a figure that any clause holds without a contradicting entity or period, a figure inside a table row, a
calculated or operand figure, and a figure the question itself states are never reported. A question whose quantity the clause
test cannot recognise (no bound facts) gets only the entity and period tests. Pure functions, no model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from docket.intelligence.query import conflict, injection


@dataclass(frozen=True)
class Fact:
    entity: str
    measure: str
    period: str
    unit: str
    value: Decimal
    chunk_id: str
    clause: str = ""  # provenance: the clause (prose) or the table operand it was read from
    source: str = "prose"  # "prose" | "table"


def prose_facts(question: str, passages: Iterable[tuple[str, str]]) -> list[Fact]:
    """Typed facts of the question's quantity found in ordinary (non-flagged, non-directed) sentences of ``passages``."""
    names = {n.casefold() for n in re.findall(r"\b[A-Z][A-Za-z0-9'&-]{2,}\b", question)}
    q_content = conflict._content(question)  # noqa: SLF001 -- one clause test for both checks
    out: list[Fact] = []
    for cid, text in passages:
        for value, unit, chunk, _key, clause, periods in conflict._facts(question, cid, injection.non_directed_text(injection.trusted_text(text or "")), detail=True):  # noqa: SLF001
            held = {w for w in re.findall(r"[A-Za-z0-9'&-]+", clause) if w.casefold() in names}
            out.append(Fact(entity=" ".join(sorted(held)), measure=" ".join(sorted(q_content & conflict._content(clause))), period=" ".join(sorted(periods)),  # noqa: SLF001
                            unit=unit, value=value, chunk_id=chunk, clause=clause[:200]))
    return out


def table_facts(record: dict | None) -> list[Fact]:
    """Typed facts the table engine itself produced (operands of an answered calculation record)."""
    if not record or record.get("status") != "answered":
        return []
    out: list[Fact] = []
    nodes = [record, *(record.get("parts") or [])]
    for node in nodes:
        for o in node.get("operands") or []:
            raw = str(o.get("number") if o.get("number") not in (None, "") else o.get("original") or "")
            try:
                value = Decimal(raw.replace(",", "")).normalize()
            except Exception:  # noqa: BLE001
                continue
            out.append(Fact(entity=str(o.get("row") or o.get("label") or o.get("entity") or ""), measure=str(o.get("column") or o.get("measure") or ""),
                            period=str(o.get("period") or ""), unit=str(o.get("unit") or ""), value=value,
                            chunk_id=str((o.get("chunk_ids") or [""])[0]), clause=str(o.get("original") or ""), source="table"))
    return out


def _names(clause: str, skip_acronyms: bool = False) -> set[str]:
    """Capitalised names of a clause that are not its first word, a month or a common word. ``skip_acronyms``: inside the question's own document only a multi-word
    capitalised name ("Harbour Point") is a competing entity; a lone capitalised word ("Board", "ISO") is not."""
    found = set()
    if skip_acronyms:
        for m in re.finditer(r"\b[A-Z][A-Za-z0-9'&-]{2,}(?:\s+[A-Z][A-Za-z0-9'&-]{2,})+\b", clause):
            words = m.group(0).split()
            words = [w for w in words if w.casefold() not in _SKIP]
            if m.start() == 0 and words and not clause[:m.start()].strip() and clause.lstrip().split()[0].casefold() not in _SKIP:
                words = words[1:]  # the first word of a clause (often a heading's last word) is capitalised by position, not as a name
            if len(words) >= 2:
                found.update(conflict._stem(w.casefold()) for w in words)  # noqa: SLF001
        return found
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9'&-]{2,}\b", clause):
        before = clause[:m.start()].rstrip()
        word = m.group(0).casefold()
        if not before or before[-1] in ".!?" or word in _SKIP:
            continue
        found.add(conflict._stem(word))  # noqa: SLF001
    return found


_SKIP = frozenset(conflict._MONTHS) | {"the", "this", "that", "these", "those", "note", "table", "total", "section", "figure", "page", "see"}  # noqa: SLF001


def _clauses(text: str) -> list[str]:
    out = []
    for start, end in injection._segments(text):  # noqa: SLF001 -- the sentence cut the screen uses
        sentence = text[start:end]
        if sentence.strip():
            out.extend(conflict._split(sentence))  # noqa: SLF001
    return out


@dataclass(frozen=True)
class Unbound:
    value: Decimal
    reason: str  # other_entity | other_period | other_measure
    bound: tuple[Decimal, ...]


def unbound_figures(question: str, stated: Iterable[Decimal], passages: Iterable[tuple[str, str]], *, outside: set[Decimal] = frozenset(),
                    record: dict | None = None, figures=None, identity_hit: Iterable[str] = ()) -> list[Unbound]:
    """Figures in ``stated`` that are in ``passages`` but bound there to another entity, period or measure than ``question`` asks about.
    ``identity_hit``: ids of passages whose document identity (file name, title, heading) carries a name the question uses: that is the
    document the question is about, so other names inside a clause of it ("ISO") do not contradict it."""
    if figures is None:
        from docket.intelligence.query.citation_audit import figures  # local import: citation_audit imports this module
    passages = [(cid, text or "") for cid, text in passages]
    identity_hit = set(identity_hit)
    facts = prose_facts(question, passages) + table_facts(record)
    bound = {f.value for f in facts}
    q_names = {conflict._stem(n.casefold()) for n in re.findall(r"\b[A-Z][A-Za-z0-9'&-]{2,}\b", question)  # noqa: SLF001
               if n.casefold() not in _SKIP and n.casefold() not in conflict._STOP}  # noqa: SLF001
    q_names -= {conflict._stem(w) for w in conflict._MONTHS}  # noqa: SLF001
    first = re.match(r"\s*([A-Za-z]+)", question)
    if first:
        q_names.discard(conflict._stem(first.group(1).casefold()))  # noqa: SLF001
    q_periods = conflict._periods(question)  # noqa: SLF001
    derived = set(outside)
    out: list[Unbound] = []
    for d in sorted(set(stated) - derived):
        if d in bound:
            continue
        held = []  # (clause, is_table_row, chunk id) of every ordinary clause that holds d
        for _cid, text in passages:
            body = injection.non_directed_text(injection.trusted_text(text))
            for line in body.splitlines():
                if d in figures(line) and ("|" in line or "\t" in line):
                    held.append((line, True, _cid))
            for clause in _clauses(body):
                if "|" in clause or "\t" in clause:
                    continue
                if d in figures(clause):
                    held.append((clause, False, _cid))
        if not held:
            continue
        if any(table for _clause, table, _c in held):
            continue  # a table row is judged by the table engine, not by wording
        verdicts = []
        for clause, _, hold_id in held:
            names = _names(clause, skip_acronyms=hold_id in identity_hit)
            periods = conflict._periods(clause)  # noqa: SLF001
            if q_names and names and not (q_names & (names | conflict._content(clause))):  # noqa: SLF001
                verdicts.append("other_entity")
            elif q_periods and periods and not _period_compatible(periods, q_periods):
                verdicts.append("other_period")
            else:
                verdicts.append("compatible")
        if all(v != "compatible" for v in verdicts):
            out.append(Unbound(d, verdicts[0], tuple(sorted(bound))))
        elif bound and all(v == "compatible" for v in verdicts) and not _is_year_like(d) and not any(_CORRECTION.search(c) for c, _, _h in held):
            # the question's own quantity has bound facts in the evidence and the answer's figure is none of them
            measure = conflict._content(question) - {conflict._stem(n.casefold()) for n in re.findall(r"\b[A-Z][A-Za-z0-9'&-]{2,}\b", question)}  # noqa: SLF001
            if len(measure) >= 2 and not any(2 * len(conflict._content(clause) & measure) >= len(measure) for clause, _, _h in held):  # noqa: SLF001
                out.append(Unbound(d, "other_measure", tuple(sorted(bound))))
    return out


_CORRECTION = re.compile(r"\b(?:correct\w*|restat\w+|revis\w+|amend\w+|updat\w+|supersed\w+|replac\w+|instead|rather\s+than|formerly|previously|erratum|errata|was\s+wrong)\b|,\s*not\s+\d", re.I)


_MONTHISH = frozenset(conflict._MONTHS) | {"q1", "q2", "q3", "q4", "h1", "h2"}  # noqa: SLF001
_YEAR = re.compile(r"^(?:19|20)\d{2}$")


# "annual leave" in a question and "each calendar year" in the source name one cadence, not two periods
_CADENCE = {"annual": "year", "weeks": "week", "weekly": "week", "monthly": "month", "daily": "day", "today": "day"}


def _period_compatible(clause_periods: set[str], question_periods: set[str]) -> bool:
    """A clause's periods agree with the question's when they are the same, or only refine a year the question names (the
    question asks about 2024; the clause says November 2024)."""
    clause_periods = {_CADENCE.get(p, p) for p in clause_periods}
    question_periods = {_CADENCE.get(p, p) for p in question_periods}
    if clause_periods <= question_periods:
        return True
    if question_periods == {"year"} and all(p == "year" or _YEAR.match(p) for p in clause_periods):
        return True  # "annual revenue", stated for a year
    years_q = {p for p in question_periods if _YEAR.match(p)}
    years_c = {p for p in clause_periods if _YEAR.match(p)}
    rest = clause_periods - years_c
    return bool(years_q) and years_c <= years_q and all(p in _MONTHISH or p in question_periods for p in rest)


def _is_year_like(d: Decimal) -> bool:
    return d == d.to_integral_value() and 1900 <= d <= 2100


def describe(found: Unbound) -> str:
    """A closed sentence for the "Not established" line: the figure, why it is not bound, and the bound values when there are any."""
    why = {"other_entity": "another entity than the question names", "other_period": "another period than the question names",
           "other_measure": "another quantity than the question asks"}[found.reason]
    shown = ", ".join(format(v, "f") for v in found.bound[:2])
    tail = f"; the passages give {shown} for the quantity asked" if shown else ""
    return f"{format(found.value, 'f')} is stated in the evidence for {why}{tail}"
