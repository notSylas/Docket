"""INT-05: what the question requires of a table answer, checked by code against what the answer rests on.

Each requirement is a JSON-serialisable record ``{"kind", "requirement", "satisfied", "evidence"}``. An unsatisfied one
downgrades the answer (``partial``; ``insufficient_evidence`` when nothing was read at all) and the answer text says what
was not established. No model reads anything here; the checks are token and structure comparisons, so they establish
that a named entity, period, operand, unit, update or direction is *present in the result*, not that it is the right one.
"""

from __future__ import annotations

import re

from docket.intelligence.tables import periods, scope
from docket.intelligence.tables.units import cell_text, fold

COMPLETE, PARTIAL, INSUFFICIENT = "complete", "partial", "insufficient_evidence"
_ARITHMETIC = frozenset({"sum", "average", "min", "max", "row_sum", "row_average", "row_min", "row_max", "difference",
                         "group", "ratio", "percent_of", "percent_change"})
# A percent or percentage question asks for a derived figure, not for the unit of a source figure; only a printed unit sign
# or a named unit counts as a cue. Word-bounded.
_UNIT_CUE = re.compile(r"[$€£%]|\b(?:usd|eur|gbp|dollars?|euros?|pounds?|kg|tonnes?|kwh|mwh|million|billion|thousands?)\b", re.I)
_DIRECTION_CUE = re.compile(r"\b(?:higher|lower|greater|larger|smaller|more|less|fewer|bigger|exceed\w*|increase\w*|decrease\w*|grew|fell|change[sd]?)\b", re.I)
_AGGREGATE_PREFIX = re.compile(r"^(?:sub[\s-]?total|total)\b[\s:\u2013\u2014-]*")  # Q2: a printed total line of an entity carries the entity's own label after this prefix
_GENERIC = frozenset({"total", "totals", "subtotal", "all", "overall", "other", "others", "average", "mean", "year", "month"})


def _req(kind: str, text: str, satisfied: bool, evidence: list[str] | None = None) -> dict:
    return {"kind": kind, "requirement": text, "satisfied": bool(satisfied), "evidence": list(dict.fromkeys(evidence or []))}


def _has(token: str, haystack: str) -> bool:
    return re.search(rf"(?<![0-9a-z]){re.escape(token)}(?![0-9a-z])", haystack) is not None


def _filters(plan) -> list:
    if hasattr(plan, "left"):
        return [*plan.left.filters, *plan.right.filters]
    return list(getattr(plan, "filters", []) or [])


def _bound_text(result, table: dict | None) -> str:
    plan = result.plan
    return fold(" ".join([
        *[t for f in _filters(plan) for t in f.texts], *result.row_labels.values(), *[o.column for o in result.operands],
        str(result.table.get("document") or ""), str(result.table.get("sheet") or ""),
        *[cell_text(c) for r in (table or {}).get("rows", []) if r["id"] in set(result.row_ids) for c in r["cells"]],
    ]))


def check(question: str, result, table: dict | None = None, *, other_bound: str = "") -> list[dict]:
    """The requirement checklist for one `OperationResult` (``table``: the table record, for entity coverage).
    ``other_bound``: what the other parts of a combined answer rest on, so a period named in the question may be covered by
    any one part."""
    plan, operands = result.plan, list(result.operands)
    asked = fold(question)
    refs = [c for o in operands for c in o.chunk_ids]
    out: list[dict] = []
    # operands: every column the plan names has a value; an arithmetic operand has a number; a pair has two
    columns = list(getattr(plan, "columns", None) or ([plan.column] if getattr(plan, "column", None) else []))
    if hasattr(plan, "left"):
        columns = [plan.left.column, plan.right.column]
    if result.operation != "count":
        missing = [c for c in columns if not any(fold(o.column) == fold(c) for o in operands)]
        if hasattr(plan, "left") and len(operands) < 2:
            missing = missing or ["second operand"]
        if not operands:
            missing = ["any operand", *missing]
        out.append(_req("operands", "every requested value was read from the table", not missing,
                        refs if not missing else [f"missing: {', '.join(missing)}"]))
        if result.operation in _ARITHMETIC:
            bare = [o.column for o in operands if o.number is None]
            out.append(_req("operand_numbers", "every figure used is a number", not bare,
                            [f"not a number: {', '.join(bare)}"] if bare else refs))
    # periods: each year the question names appears in what the answer rests on
    years = periods.asked_years(question)
    if years:
        bound = _bound_text(result, table) + " " + other_bound
        for year in sorted(years):
            out.append(_req("period", f"the period {year} is covered", _has(year, bound), refs if _has(year, bound) else [year]))
    # scope: "over all three years", "each year combined", "across all regions" claim more than one column or row
    if result.operation != "count":
        short = scope.period_shortfall(question, plan, table)
        if short is not None:
            out.append(_req("scope", f"{short.claimed} is covered (the table offers {', '.join(short.names)}; "
                                     f"{short.covered} of {short.expected} used)", False, [f"{short.covered} of {short.expected}"]))
        for row_short in scope.row_shortfall(question, plan, table):
            out.append(_req("scope", f"{row_short.claimed} are covered ({row_short.covered} of {row_short.expected} named)",
                            False, [f"{row_short.covered} of {row_short.expected}"]))
    # entities: a row of the table that the question names by its label is among the rows used
    if table is not None:
        used = set(result.row_ids)
        skip = periods.aggregate_rows(table)
        by_label: dict[str, list[str]] = {}
        for row in table["rows"]:  # a label may head several rows (one per section or month): any of them covers it
            label = fold(cell_text(row["cells"][0])).strip() if row["cells"] else ""
            if (len(label) < 3 or label in _GENERIC or label.isdigit() or row["id"] in skip or not _has(label, asked)):
                continue
            by_label.setdefault(label, []).append(row["id"])
        used_labels = {fold(cell_text(r["cells"][0])).strip() for r in table["rows"] if r["id"] in used and r["cells"]}
        used_bare = {_AGGREGATE_PREFIX.sub("", u).strip() for u in used_labels}  # "Subtotal - Environment and Highways" IS that entity's total line
        for label, ids in by_label.items():
            covered = any(i in used for i in ids) or label in used_bare
            out.append(_req("entity", f"{label} is covered", covered, refs if covered else [label]))
    # an explicit list of names: each gets its own row
    for f in _filters(plan):
        if f.op == "in":
            rows = len({o.row_id for o in operands})
            out.append(_req("entity", f"all {len(f.values)} named rows are covered", rows >= len(f.values), refs))
    # units: a question that names a unit or currency gets a figure whose unit the source states
    if result.operation in _ARITHMETIC and _UNIT_CUE.search(question):
        known = bool(result.unit) and result.unit != "no stated unit"
        out.append(_req("units", "the unit of the figure is stated by the source", known, refs if known else ["no stated unit"]))
    # revision: a later update to a figure used here was applied, or the question asked for the original
    pending = [o for o in operands if o.adjustment and not o.adjustment.get("applied")]
    if result.revision is not None and (pending or result.answer_status == "partial"):
        as_of = (result.revision or {}).get("as_of")
        out.append(_req("revision", "a stated later update to a figure used here was considered", as_of == "original",
                        ["update stated but not applied"]))
    # measure: a generic word ("the sales", "the results") over several measure columns that none of the headings names
    offered = scope.measure_ambiguity(question, plan, table)
    if offered:
        out.append(_req("measure", f"which measure the question means is established (the table offers {', '.join(offered)})", False, refs))
    # comparison direction
    if (hasattr(plan, "left") or result.operation == "compare") and _DIRECTION_CUE.search(question):
        established = result.operation == "difference" or result.relation in ("greater", "less", "equal")
        out.append(_req("direction", "the direction of the comparison is established", established, refs))
    return out


def status_for(requirements: list[dict]) -> str:
    unmet = [r for r in requirements if not r["satisfied"]]
    if not unmet:
        return COMPLETE
    nothing = any(r["kind"] == "operands" and any(str(e).startswith("missing: any operand") for e in r["evidence"]) for r in unmet)
    return INSUFFICIENT if nothing else PARTIAL


def note(requirements: list[dict]) -> str | None:
    unmet = [r["requirement"] for r in requirements if not r["satisfied"]]
    if not unmet:
        return None
    return "Not established: " + "; ".join(dict.fromkeys(unmet)) + ". The figure above is given only for what was read."


def qualify(outcome, question: str, results: list, tables: list[dict | None]) -> None:
    """Attach the checklist to a TableOutcome's record; downgrade ``answer_status`` and say so in the answer text."""
    checklist: list[dict] = []
    bounds = [_bound_text(r, t) for r, t in zip(results, tables)]
    for number, (result, table) in enumerate(zip(results, tables), 1):
        others = " ".join(b for i, b in enumerate(bounds) if i != number - 1)
        for item in check(question, result, table, other_bound=others):
            checklist.append({**item, "part": number} if len(results) > 1 else item)
    outcome.record["requirements"] = checklist
    status = status_for(checklist)
    if status == COMPLETE:
        return
    if outcome.record.get("answer_status") != PARTIAL or status == INSUFFICIENT:
        outcome.record["answer_status"] = status
    text = note(checklist)
    if text and outcome.answer:
        outcome.answer = f"{outcome.answer}\n{text}"
