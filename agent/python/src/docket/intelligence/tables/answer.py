"""The answer text, built from a result or a refusal. No model writes any of it."""

from __future__ import annotations

import re
from decimal import Decimal

from docket.intelligence.tables.engine import MAX_CITED_PASSAGES, VERIFIED, OperationResult, Operand
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import display_unit
from docket.intelligence.tables.plan import Aggregate, ColumnsSum, Count, ExtremumLookup, Filter, GroupBy, Pairwise, RowAggregate

_SIGNS = {"eq": "is", "ne": "is not", "gt": "is over", "gte": "is at least", "lt": "is under", "lte": "is at most", "in": "is one of"}
_AGGREGATES = {"sum": "Sum", "average": "Average", "min": "Lowest", "max": "Highest"}
_EMPTY = "empty (no value; not zero)"
_MARKED = re.compile(r"\b(?:equals|equal to|plus|less|add|minus):\s", re.IGNORECASE)


def _clean(text: str) -> str:
    """One line with no characters that could pass for a citation tag."""
    return " ".join(str(text).replace("[", "(").replace("]", ")").split())


def _said(filters: list[Filter]) -> str:
    return " and ".join(f"{_clean(f.column)} {_SIGNS[f.op]} {_clean(f.shown)}" for f in filters)


def _amount(number: str, unit: str | None) -> str:
    text = f"{Decimal(number):,f}"
    if not unit or unit == "no stated unit":
        return text
    if unit == "%":
        return f"{text}%"
    return f"{text} {display_unit(unit).replace(' %', '%')}"


def _source_states_unit(o: Operand) -> bool:
    """The source itself states the unit of this cell (a caption, a heading or a declaring sentence), so it is shown with the value."""
    info = o.unit_info
    return bool(isinstance(info, dict) and info.get("status") == "stated" and info.get("sources"))


def _suffix(o: Operand, units: bool = False) -> str:
    """The unit written after a quoted cell, when the source states one and the cell does not print it itself."""
    printed = (o.original or "").strip()
    if not ((units or _source_states_unit(o)) and printed and o.unit and o.unit not in ("no stated unit", "%")):
        return ""
    return f" {display_unit(o.unit)}"


def _shown(o: Operand) -> str:
    """The cell as printed, or, when a stated update was applied (INT-04), the revised figure with the printed one."""
    printed = o.original or ""
    if o.adjustment and o.adjustment.get("applied"):
        return f"{Decimal(o.adjustment['revised_number']):,f} (revised; printed {printed or 'none'})"
    return printed


# A printed amount: digits with separators, perhaps a currency sign or code or a percent sign.
_AMOUNT = re.compile(r"[^\w\s]?\s?\d[\d,. ]*\s?(%|[A-Z]{3})?")


def render(result: OperationResult, *, percents: dict[tuple[str, str], str] | None = None, units: bool = False) -> str:
    labels = {e.chunk_id: e.citation_label for e in result.evidence}
    headings = {  # passages no operand points at: the column headings
        e.citation_label for e in result.evidence
        if not any(e.chunk_id in o.chunk_ids for o in result.operands)
    }

    def cites(*operands: Operand) -> str:
        found = list(dict.fromkeys(labels[c] for o in operands for c in o.chunk_ids if c in labels))
        return " ".join(found[:MAX_CITED_PASSAGES])

    plan, operands, lines = result.plan, result.operands, []
    if result.verification != VERIFIED:
        word = "inferred" if result.verification == "inferred" else "not checked against the page"
        lines.append(f"Not verified ({word}); please check the cited page.")
    if result.operation == "lookup":
        lines.append(f"Where {_said(list(plan.filters))}:")
        lines += [
            f"- {_clean(o.column)}: {_EMPTY if not (o.original or '').strip() else _clean(_shown(o))}"
            f"{f' ({percents[o.row_id, o.column_id]}%)' if percents and (o.row_id, o.column_id) in percents else ''}"
            f"{_suffix(o, units)} {cites(o)}"
            for o in operands
        ]
        if len(plan.filters) and sum(1 for o in operands if _AMOUNT.fullmatch((o.original or '').strip())) >= 2 and len({o.row_id for o in operands}) == 1:
            lines.append("These figures are quoted as printed; nothing was calculated from them.")
    elif result.operation == "filter":
        lines.append(f"{result.value} rows where {_said(list(plan.filters))}:")
        for row_id in result.row_ids:
            mine = [o for o in operands if o.row_id == row_id]
            values = "; ".join(
                f"{_clean(o.column)}: {_EMPTY if not (o.original or '').strip() else _clean(o.original)}" for o in mine
            )
            lines.append(f"- {values} {cites(*mine)}")
    elif isinstance(plan, Pairwise):
        for side, operand in zip((plan.left, plan.right), operands):
            lines.append(
                f"- {_clean(operand.column)} where {_said(list(side.filters))}: "
                f"{_clean(_shown(operand))}{_suffix(operand, units)} {cites(operand)}"
            )
        amount = _amount(result.value, result.unit)
        if result.operation == "difference":
            lines.append(f"Difference (first minus second): {amount} {cites(*operands)}")
        elif result.relation == "equal":
            lines.append(f"The two values are equal. {cites(*operands)}")
        else:
            by = _amount(format(abs(Decimal(result.value)), "f"), result.unit)
            lines.append(f"The first is {result.relation} than the second, by {by}. {cites(*operands)}")
    elif isinstance(plan, RowAggregate):
        value = _amount(result.rounded or result.value, result.unit)
        approx = " (rounded)" if result.rounded else ""
        base = result.operation.removeprefix("row_")
        holders = [o for o in operands if base in ("min", "max") and Decimal(o.number) == Decimal(result.value)]
        named = ", ".join(_clean(o.column) for o in holders[:5])
        named = f", in {named}" if named else ""
        lines.append(
            f"{_AGGREGATES[base]} across {', '.join(_clean(c) for c in plan.columns)} where {_said(list(plan.filters))}: "
            f"{value}{approx}{named} {cites(*(holders or operands))}"
        )
        lines.append("Values used:")
        lines += [f"- {_clean(o.column)}: {_clean(_shown(o))} {cites(o)}" for o in operands]
    elif isinstance(plan, GroupBy):
        where = f" where {_said(list(plan.filters))}" if plan.filters else ""
        measure = "rows" if plan.aggregate == "count" else f"{_clean(plan.column)} ({plan.aggregate})"
        if plan.pick == "all":
            lines.append(f"{measure.capitalize()} by {_clean(plan.group_by)}{where}:")
            for group in result.groups:
                members = [o for o in operands if o.row_id in group["rows"]]
                lines.append(f"- {_clean(group['group'])}: {_amount(group['rounded'] or group['value'], result.unit)} {cites(*members)}")
        else:
            word = "highest" if plan.pick == "max" else "lowest"
            winners = result.groups
            members = [o for o in operands if any(o.row_id in g["rows"] for g in winners)]
            names = " and ".join(_clean(g["group"]) for g in winners)
            value = _amount(result.rounded or result.value, result.unit)
            lines.append(f"{names} has the {word} {measure} by {_clean(plan.group_by)}{where}: {value} {cites(*members)}")
            lines.append(f"Compared across {len(result.row_ids)} rows; every group's values are in the calculation record.")
    elif isinstance(plan, ExtremumLookup):
        word = "highest" if plan.pick == "max" else "lowest"
        ranked, shown = operands[0], operands[1:]
        label = _clean(result.row_labels.get(ranked.row_id, ranked.row_id))
        where = f" among the rows where {_said(list(plan.filters))}" if plan.filters else ""
        lines.append(f"{label} has the {word} {_clean(ranked.column)}{where}: {_clean(_shown(ranked))}{_suffix(ranked, units)} {cites(ranked)}")
        for o in shown:
            lines.append(
                f"- {_clean(o.column)} of {label}: {_EMPTY if not (o.original or '').strip() else _clean(_shown(o))}"
                f"{_suffix(o, units)} {cites(o)}"
            )
    elif isinstance(plan, ColumnsSum):
        where = f" where {_said(list(plan.filters))}" if plan.filters else ""
        value = _amount(result.value, result.unit)
        lines.append(f"Sum of {', '.join(_clean(c) for c in plan.columns)} over {len(result.row_ids)} rows{where}: {value} {cites(*operands)}")
    else:
        where = f" where {_said(list(plan.filters))}" if plan.filters else ""
        if result.operation == "count":
            column = f" with a value in {_clean(plan.column)}" if plan.column else ""
            lines.append(f"Count of rows{where}{column}: {result.value} {cites(*operands)}")
        else:
            value = _amount(result.rounded or result.value, result.unit)
            approx = " (rounded)" if result.rounded else ""
            holders = []
            if result.operation in ("min", "max"):
                holders = [o for o in operands if Decimal(o.number) == Decimal(result.value)]
            named = ", ".join(_clean(result.row_labels[o.row_id]) for o in holders[:5])
            named = f", for {named}" if named else ""
            lines.append(
                f"{_AGGREGATES[result.operation]} of {_clean(plan.column)} over {len(result.row_ids)} rows{where}: "
                f"{value}{approx}{named} {cites(*(holders or operands))}"
            )
    if isinstance(result.plan, (Aggregate, Count)) and any(f.op == "in" for f in result.plan.filters):
        # Several rows were selected by name: show each operand, so the calculation can be checked by eye.
        lines.append("Values used:")
        for operand in operands:
            label = _clean(result.row_labels.get(operand.row_id, operand.row_id))
            lines.append(f"- {label}: {_clean(_shown(operand))} {cites(operand)}")
    stored = [
        _clean(label) for row_id in result.row_ids[:5] if (label := result.row_labels.get(row_id))
        and _MARKED.search(label)
    ]
    if stored and not all(label in "\n".join(lines) for label in stored):
        # the stored label carries its accounting marker ("Equals:", "Less:"): say which row was read
        lines.append("Row label as stored: " + "; ".join(dict.fromkeys(stored)) + ".")
    document = _clean(result.table["document"])
    sheet = f", sheet {_clean(result.table['sheet'])}" if result.table.get("sheet") else ""
    lines += [f"Note: {_clean(note)}." for note in result.notes]
    if not result.evidence_complete:
        lines.append("Only the first passages are cited here; every value used is in the calculation record.")
    footer = f"Computed by Docket from the table in {document}{sheet}."
    if headings:
        footer += " Column headings: " + " ".join(sorted(headings))
    lines.append(footer)
    return "\n".join(line.rstrip() for line in lines)


def render_limitation(refusal: Refusal, document: str | None) -> str:
    where = f" in {_clean(document)}" if document else ""
    return (
        f"Docket did not calculate this from the table{where}: {_clean(refusal.message)}. "
        "No figure is given rather than an unreliable one."
    )


_ALTERNATIVES_HEAD = {
    "source_categories": "The question can be read more than one way. Each reading below is supported by the table and is "
                         "reported separately; nothing is combined and none is chosen for you.",
    "source_rows": "The question names a line that appears more than once in the table, under different headings. Each "
                   "occurrence is reported separately with the heading it sits under; none is chosen for you.",
    "source_versions": "More than one document answers this, and the question does not say which. Each document's own "
                       "answer is reported separately; the figures are not combined or reconciled.",
}


def render_alternatives(kind: str, results: list, *, units: bool = False) -> str:
    """Each alternative's own rendering under its label (a column value, or the document it comes from)."""
    lines = [_ALTERNATIVES_HEAD[kind]]
    if kind == "source_versions":
        values = {tuple(o.original for o in item.operands) if item.operation in ("lookup", "filter") else item.value
                  for _, item in results}
        lines.append("The documents give different figures." if len(values) > 1 else "The documents give the same figure.")
    for number, (label, item) in enumerate(results, 1):
        lines += ["", f"{number}. {_clean(label)}", render(item, units=units)]
    return "\n".join(lines)


_COMBINE_HEAD = {
    "difference": "Two separate table calculations were combined by Docket (first minus second).",
    "ratio": "Two separate table calculations were combined by Docket (first divided by second).",
    "percent_of": "Two separate table calculations were combined by Docket (first as a percentage of second).",
    "compare": "Two separate table calculations were compared by Docket.",
    "report": "Separate table calculations, each over its own table; no combination is claimed.",
    "sum": "Two separate table calculations were added by Docket.",
    "percent_change": "Two separate table calculations were compared by Docket (percentage change from the base period the question names to the other).",
}


def _source_name(result) -> str:
    """The document (and sheet) a part was read from, so a combined statement says WHICH source each figure is."""
    table = result.table or {}
    name = str(table.get("document") or "the table")
    return f"{name}, sheet {table['sheet']}" if table.get("sheet") else name


def render_combined(combined, *, units: bool = False) -> str:
    """Each part exactly as the engine reported it, then the one combined figure computed by code, with the
    citations of every figure it rests on. A combination that could not be made says so and is not claimed."""
    lines = [_COMBINE_HEAD.get(combined.kind, _COMBINE_HEAD["report"])]
    labels: list[str] = []
    for number, result in enumerate(combined.parts, 1):
        lines.append(f"Part {number}:")
        lines.append(render(result, units=units))
        found = {e.chunk_id: e.citation_label for e in result.evidence}
        labels += [found[c] for o in result.operands for c in o.chunk_ids if c in found]
    cites = " ".join(dict.fromkeys(labels))
    if combined.value is not None:
        ordinals = ("first", "second", "third")
        named = "; ".join(f"{ordinals[i]} = {_source_name(r)}" for i, r in enumerate(combined.parts[:3]))
        lines.append(f"Combined result ({combined.kind.replace('_', ' ')}): {combined.shown} ({combined.formula}; {named}). {cites}".rstrip())
    lines += [f"Note: {_clean(n)}" for n in combined.notes]
    return "\n".join(lines)
