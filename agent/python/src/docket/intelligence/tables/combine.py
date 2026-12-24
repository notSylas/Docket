"""Several independent table calculations, each over its own authorized table, combined by code.

A question can need two figures that live in different tables or documents ("which dataset reported the larger
anomaly", "deficit as a percentage of consumer credit"). The planner may propose one `combine` plan: two or three
ordinary single-table plans (``parts``) plus how to combine their figures (``difference``, ``ratio``, ``percent_of``,
``compare`` or ``report`` for no arithmetic). Nothing here is new machinery for reading tables:

* every part is a normal plan, validated against its own table with the normal grounding checks, and executed by the
  normal engine on the caller's authorized scope (a part naming an unauthorized table is refused as before);
* the question's numbers must be carried by the parts collectively (`numeric_constraints` over the union);
* the combination is arithmetic in code over verified scalar results, done only when the sources' units are
  compatible; otherwise the separate results are still reported and the combination is stated as not computed;
* a refusal in any part refuses the whole request (no partial figure is presented as the answer).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation

from docket.intelligence.tables import executor, semantics
from docket.intelligence.tables.engine import OperationResult
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import fold, Unit

PERIOD_COMBINES = ("sum", "percent_change")  # offered only with `table_period_binding`
COMBINES = ("difference", "ratio", "percent_of", "compare", "report", *PERIOD_COMBINES)
MAX_PARTS = 3
_SCALES = {"thousands": Decimal(10) ** 3, "millions": Decimal(10) ** 6, "billions": Decimal(10) ** 9,
           "trillions": Decimal(10) ** 12}
_WORDS = {
    "difference": re.compile(r"\b(?:difference|how much (?:more|less|larger|smaller|higher|lower|greater|bigger)|"
                             r"(?:larger|smaller|higher|lower|greater|bigger|more|less) by|by how much|gap|how many (?:more|fewer|less)|"
                             r"increase|decrease|change)\b"),
    "sum": re.compile(r"\b(?:plus|combined|altogether|together|sum of|added)\b"),
    # only wording that fixes the direction: from one period to another, or between them
    "percent_change": re.compile(r"(?=.*\b(?:change|increase|decrease|growth|grow|grew|rise|rose|fall|fell)\b)(?=.*(?:\bfrom\b.+\bto\b|"
                                 r"\bbetween\b.+\band\b))(?=.*\b(?:percent(?:age)?|per cent)\b|.*%)(?!.*\bthan\b)"),
    "ratio": re.compile(r"\b(?:times|ratio|multiple|as (?:large|big|high|much) as|fold)\b"),
    "percent_of": re.compile(r"\b(?:percent(?:age)?|per cent|share|proportion|fraction)\b|%"),
    "compare": re.compile(r"\b(?:which|larger|smaller|higher|lower|greater|bigger|more|less|exceed|agree|differ|"
                          r"add(?:s)? up|sums? to|equals?|match(?:es)?|reconcile[sd]?|tie[sd]? (?:out|to))\b"),
}
_TIMES_LARGER = re.compile(r"\btimes\s+(?:larger|greater|more|higher|bigger|as)\b|\bhow many times\s+(?:larger|greater|more|higher|bigger)\b")


@dataclass
class Combined:
    kind: str
    parts: list[OperationResult]
    value: Decimal | None = None  # the combined figure (None for report, or when not computed)
    shown: str = ""
    formula: str = ""
    notes: list[str] = field(default_factory=list)
    normalized_operands: list[dict] = field(default_factory=list)
    unmet: tuple[str, str] | None = None  # (refusal code, reason) when the requested combination could not be computed
    execution: dict | None = None  # the Rust core's check of the arithmetic (only when `rust_execution` is not "python")

    def to_record(self) -> dict:
        return {"combine": self.kind, "value": None if self.value is None else format(self.value, "f"),
                **({"combination_computed": False, "combination_unmet": {"code": self.unmet[0], "reason": self.unmet[1]}} if self.unmet else {}),
                "shown": self.shown, "formula": self.formula, "notes": self.notes,
                **({"normalized_operands": self.normalized_operands} if self.normalized_operands else {}),
                **({"rust_execution": self.execution} if self.execution else {}),
                "parts": [p.to_record() for p in self.parts]}


def words_support(kind: str, question: str) -> bool:
    """The question's own words ask for this combination (a planner cannot add arithmetic the user did not ask for)."""
    if kind == "percent_change" and re.search(r"\bpercentage[- ]points?\b|\bpp\b", fold(question)):
        return False  # a change in percentage points is a difference of two percentages, not a percent change
    return kind == "report" or bool(_WORDS[kind].search(fold(question)))


def scalar(result: OperationResult) -> tuple[Decimal, str | None]:
    """The one figure a part rests on: a single looked-up cell, or an aggregate / count / difference value."""
    if result.operation == "lookup":
        cells = [o for o in result.operands if o.number is not None]
        if len(cells) != 1 or len(result.operands) != 1:
            raise Refusal("unsupported", "a part of a combined calculation must resolve to exactly one figure")
        return Decimal(cells[0].number), result.unit or cells[0].unit
    if result.operation in ("sum", "average", "min", "max", "row_sum", "row_average", "row_min", "row_max", "count", "difference",
                            "columns_sum", "group") and result.value is not None:
        return Decimal(result.value), result.unit
    raise Refusal("unsupported", "a part of a combined calculation must resolve to exactly one figure")


def _unit_parts(unit: str | None) -> tuple[set[str], Decimal | None, bool]:
    words = [w for w in (unit or "").split() if w != "no" and w != "stated" and w != "unit"]
    scale = next((_SCALES[w] for w in words if w in _SCALES), None)
    percent = "%" in words
    rest = {w for w in words if w not in _SCALES and w != "%"}
    return rest, scale, percent


_PERIOD_WORDS = re.compile(
    r"\b(?:q[1-4]|h[12]|[1-4](?:st|nd|rd|th)? quarter|quarter|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|full year|year|fy|month|week)\b|\d+")


def _measure_signature(column: str) -> str:
    """A column's name without its period: "Q1 Revenue" and "Q2 Revenue" are one measure in two periods."""
    return " ".join(_PERIOD_WORDS.sub(" ", fold(column).replace("_", " ")).split())


def measures_compatible(a: OperationResult, b: OperationResult) -> bool:
    """Whether two figures of ONE table may be assumed to share its unit: the same column, or columns that differ only by
    the period they cover. Sitting in the same table is not evidence of one unit (a count column beside a currency
    column); anything else needs the sources to state a unit."""
    from docket.intelligence.tables.question import _measure_columns

    cols_a = {fold(c) for c in _measure_columns(a.plan)} if getattr(a, "plan", None) is not None else set()
    cols_b = {fold(c) for c in _measure_columns(b.plan)} if getattr(b, "plan", None) is not None else set()
    if not cols_a or not cols_b:
        return False
    if cols_a == cols_b:
        return True
    sig_a, sig_b = {_measure_signature(c) for c in cols_a}, {_measure_signature(c) for c in cols_b}
    return len(sig_a) == 1 and sig_a == sig_b and "" not in sig_a


def align(kind: str, ua: str | None, ub: str | None, *, same_table: bool = False,
          physical: bool = False) -> tuple[Decimal, Decimal, str | None]:
    """Multipliers that bring both figures to a common unit, and a note. Refuses when the sources' units cannot be
    reconciled from what they state (never guesses a scale). Two figures of DIFFERENT tables that both state no unit at all
    are not shown to share one: absent metadata is not agreement (figures of one table share its unit)."""
    ra, sa, pa = _unit_parts(ua)
    rb, sb, pb = _unit_parts(ub)
    if pa and pb and kind == "sum":
        # The plan carries no common denominator or disjoint-share proof.
        # Other supported operations on percentages retain their own semantics.
        raise Refusal("incompatible_units", "percentage addition needs source-backed denominator and share semantics")
    if physical:
        shares = same_table and kind in ("difference", "sum", "compare", "percent_change")
        if not shares and not (ra or rb or sa is not None or sb is not None or pa or pb):
            # figures of one table share its unit (the rule the non-physical path applies); across tables, absence is not agreement
            raise Refusal("incompatible_units", "the operands do not establish a unit; unknown units cannot be assumed compatible")
        if ra != rb and not (pa or pb or sa or sb):
            # A physical factor never interprets currencies, counts, unknowns or percentages.
            from docket.intelligence.tables.physical import factor

            try:
                if len(ra) != 1 or len(rb) != 1:
                    raise ValueError("compound or unknown unit")
                fb = factor(next(iter(rb)), next(iter(ra)), enabled=True)
            except ValueError:
                if kind == "ratio":
                    raise Refusal("unsupported", "this dimensionful ratio needs a compound result unit; the current combined-result format cannot preserve it") from None
                raise Refusal("incompatible_units", f"the figures have incompatible or unsupported dimensions ({ua}; {ub})") from None
            return Decimal(1), fb, f"physical units aligned to {ua}: 1 {ub} = {fb} {ua}"
    if not same_table and not (ra or rb or sa is not None or sb is not None or pa or pb):
        raise Refusal("incompatible_units", "neither source states a unit for its figure, so the two are not shown to be in the same unit")
    if pa != pb:
        raise Refusal("incompatible_units", "one figure is a percentage and the other is not")
    if bool(ra) != bool(rb):  # a stated unit against none: an unknown unit is not taken to be the stated one
        raise Refusal("incompatible_units", f"one figure states a unit and the other does not ({ua or 'no stated unit'}; {ub or 'no stated unit'})")
    if ra and rb and ra != rb:
        if kind == "ratio":
            raise Refusal("unsupported", "this dimensionful ratio needs a compound result unit; the current combined-result format cannot preserve it")
        raise Refusal("incompatible_units", f"the figures are not in the same unit ({ua}; {ub})")
    if (sa is None) != (sb is None):
        raise Refusal("incompatible_units", "one source states a scale (for example thousands or millions) and the "
                                           "other does not, so the two cannot be put on one scale from the sources")
    if sa is not None and sb is not None and sa != sb:
        return sa, sb, f"scales brought together: {ua} and {ub}"
    return Decimal(1), Decimal(1), None


_EXTREMA = ("min", "max", "row_min", "row_max")
_MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def extremum_labels(result: OperationResult) -> list[str]:
    """What names the rows (or columns) that hold a minimum or maximum, every tie included."""
    if result.operation not in _EXTREMA or result.value is None:
        return []
    held = [o for o in result.operands if o.number is not None and Decimal(o.number) == Decimal(result.value)]
    if result.operation.startswith("row_"):
        return [o.column for o in held]
    seen, labels = set(), []
    for o in held:
        if o.row_id not in seen:
            seen.add(o.row_id)
            labels.append(result.row_labels.get(o.row_id, o.row_id))
    return labels


def _month_of(label: str) -> int | None:
    text = fold(label.split(": ", 1)[-1])
    found = re.match(r"^(?:19|20)\d{2}[-/ ]?(0[1-9]|1[0-2])$", text)
    if found:
        return int(found.group(1))
    word = re.match(r"^([a-z]{3})[a-z]*\.?$", text)
    return _MONTH_NAMES.index(word.group(1)) + 1 if word and word.group(1) in _MONTH_NAMES else None


def _agreement(first: OperationResult, second: OperationResult) -> tuple[str, str] | None:
    """When both parts are minimum/maximum results: the months they name, compared by code. None when a label is not a month."""
    labels = [extremum_labels(first), extremum_labels(second)]
    months = [[_month_of(x) for x in group] for group in labels]
    if not all(labels) or any(m is None for group in months for m in group):
        return None
    a, b = sorted(set(months[0])), sorted(set(months[1]))
    name = lambda ms: ", ".join(_MONTH_NAMES[m - 1].capitalize() for m in ms)  # noqa: E731
    text = f"first names {name(a)}; second names {name(b)}"
    if a == b:
        return f"the two sources name the same month ({name(a)})", text
    return f"the two sources do not name the same month: {text}", text


def _amount(value: Decimal, places: int = 2) -> str:
    return f"{value.quantize(Decimal(10) ** -places):,f}"


def _part_of_whole(part: OperationResult, whole: OperationResult) -> bool:
    """Only source-cell inclusion (or counted-row inclusion) establishes a share.

    Matching dimensions, a model proposal, and two plausible numbers alone do
    not prove that one value is part of the other.
    """
    if part.table.get("evidence_version_id") != whole.table.get("evidence_version_id"):
        return False
    if part.table.get("table_id") != whole.table.get("table_id"):
        return False
    if part.verification != "verified" or whole.verification != "verified":
        return False
    if not part.evidence_complete or not whole.evidence_complete:
        return False
    if part.operation == whole.operation == "count":
        return (getattr(part.plan, "column", None) == getattr(whole.plan, "column", None)
                and bool(part.row_ids) and set(part.row_ids) <= set(whole.row_ids))
    if part.operation not in ("lookup", "sum") or whole.operation != "sum":
        return False
    cells = lambda r: {(o.row_id, o.column_id, o.number) for o in r.operands}
    return bool(part.operands) and cells(part) <= cells(whole)


def combine_results(kind: str, question: str, parts: list[OperationResult], *, physical: bool = False,
                    part_of_whole: str | None = None) -> Combined:
    out = Combined(kind, parts)
    if kind == "report":
        return out
    if len(parts) != 2:
        raise Refusal("unsupported", f"{kind} combines exactly two figures")
    (a, ua), (b, ub) = scalar(parts[0]), scalar(parts[1])
    original_units = ua, ub
    ua = "count" if parts[0].operation == "count" else ua
    ub = "count" if parts[1].operation == "count" else ub
    try:
        same = (parts[0].table.get("table_id") is not None and parts[0].table.get("table_id") == parts[1].table.get("table_id")
                and measures_compatible(parts[0], parts[1]))
        fa, fb, note = align(kind, ua, ub, same_table=same, physical=physical)
    except Refusal as refusal:
        out.notes.append(f"The two figures were not combined: {refusal.message}.")
        out.kind = "report"
        out.unmet = (refusal.code, refusal.message)
        return out
    if note:
        out.notes.append(note)
    x, y = a * fa, b * fb  # both in one unit (base units when the sources' scales differed)
    if kind == "percent_of" and part_of_whole and y > 0 and 0 <= x <= y:
        out.notes.append("Part of the whole, shown by the table's own figures: " + part_of_whole + ".")
    elif kind == "percent_of" and (not _part_of_whole(*parts) or y <= 0 or x < 0 or x > y):
        out.kind = "report"
        out.notes.append("The percentage was not computed: a valid source-backed part-to-whole relationship is not established.")
        out.unmet = ("incomplete_data", "a valid source-backed part-to-whole relationship is not established")
        return out
    if physical:
        out.normalized_operands = [
            {"original_value": str(v), "original_unit": u, "factor": str(f), "normalized_value": str(v * f),
             "target_unit": ua if fa == 1 else " ".join(sorted(_unit_parts(ua)[0])),
             "operands": [o.to_record() for o in p.operands]}
            for v, u, f, p in zip((a, b), original_units, (fa, fb), parts)
        ]
    trim = lambda v: _amount(v, 4).rstrip("0").rstrip(".")  # noqa: E731
    combined_value = _computed(kind, parts, (a, b), (ua, ub), (fa, fb), bool(physical and note and note.startswith("physical")), out)
    try:
        if kind == "difference":
            out.value = combined_value()
            out.formula = f"first minus second = {trim(x)} - {trim(y)}"
            out.shown = trim(out.value)
            if physical and _unit_parts(ua)[2] and _unit_parts(ub)[2]:
                out.shown += " percentage points"
        elif kind == "sum":
            out.value = combined_value()
            out.formula = f"first plus second = {trim(x)} + {trim(y)}"
            out.shown = trim(out.value)
        elif kind == "percent_change":  # the parts arrive with the base first (the question's own order, else time order)
            if x <= 0:
                raise Refusal("unsupported", "a percentage change from zero or a negative figure is not defined")
            out.value = combined_value()
            out.formula = f"(comparison - base) / base x 100 = ({trim(y)} - {trim(x)}) / {trim(x)} x 100"
            out.shown = _amount(out.value) + "%"
        elif kind == "compare" and parts[0].operation in _EXTREMA and parts[1].operation in _EXTREMA and _agreement(*parts):
            said, text = _agreement(*parts)  # type: ignore[misc]
            out.value = abs(combined_value())
            out.formula = f"highest values {trim(x)} and {trim(y)}"
            out.shown = said
        elif kind == "compare":
            out.value = abs(combined_value())
            out.formula = f"{trim(x)} versus {trim(y)}"
            out.shown = "the two figures are equal" if x == y else (
                f"the {'first' if x > y else 'second'} is larger by {trim(abs(x - y))}")
        elif kind == "ratio":
            out.value = combined_value()
            out.formula = f"first / second = {trim(x)} / {trim(y)}"
            out.shown = _amount(out.value)
            if _TIMES_LARGER.search(fold(question)) and out.value < 1:
                raise Refusal("plan_mismatch", "the question asks how many times larger the first is, but the first "
                                               "figure is the smaller one, so the order of the parts does not match it")
        else:  # percent_of
            out.value = combined_value()
            out.formula = f"first / second x 100 = {trim(x)} / {trim(y)} x 100"
            out.shown = _amount(out.value) + "%"
    except (ZeroDivisionError, InvalidOperation):
        raise Refusal("unsupported", "the second figure is zero, so the combination is undefined") from None
    if physical and note and note.startswith("physical units aligned") and kind in ("sum", "difference", "compare"):
        out.shown += f" {ua}"
    return out


_RUST_OPERATION = {"difference": "difference", "compare": "difference", "sum": "sum", "percent_change": "percent_change",
                   "ratio": "divide", "percent_of": "percent_of_total"}


def _computed(kind: str, parts: list[OperationResult], values, units, factors, physical: bool, out: "Combined"):
    """The combination's one arithmetic step, through the executor. Returns a thunk so that the refusals above it keep their
    order; ``precision`` 28 is the default context this code has always run under."""

    def reference() -> executor.Computed:
        x, y = values[0] * factors[0], values[1] * factors[1]
        if kind == "sum":
            result = x + y
        elif kind == "percent_change":
            result = (y - x) / x * 100
        elif kind == "ratio":
            result = x / y
        elif kind == "percent_of":
            result = x / y * 100
        else:
            result = x - y
        unit = _contract_unit(units[0])
        if factors[0] != 1 or factors[1] != 1:  # converted: the source's scale word no longer applies
            unit = replace(unit, scale=None)
        if kind in ("percent_change", "percent_of"):
            unit = Unit(percent=True)
        elif kind == "ratio":
            unit = Unit()
        return executor.Computed(value=format(result, "f"), unit=unit)

    def bound():
        operands = []
        for part, value, unit, factor in zip(parts, values, units, factors):
            cells = ",".join(sorted(f"{o.row_id}/{o.column_id}" for o in part.operands))
            operands.append(executor.operand(
                f"{part.table.get('table_id')}|{part.operation}|{cells}", value, _contract_unit(unit),
                version_id=part.table.get("evidence_version_id") or "", factor=format(factor, "f"),
                evidence=semantics.part_evidence(part)))
        allowed = set(parts[0].authorized) & set(parts[1].authorized)
        return operands, {"authorized_versions": sorted(allowed), "expected_operands": 2,
                          "aligned_by_factor": True, "physical_conversion": physical}

    def value() -> Decimal:
        computed, out.execution = executor.run(_RUST_OPERATION[kind], reference, bound, precision=28)
        return Decimal(computed.value)

    return value


def _contract_unit(unit: str | None) -> Unit:
    """A part's unit string as the typed unit: its scale word, its percent sign, and everything else as one dimension."""
    rest, _scale, percent = _unit_parts(unit)
    scale = next((w for w in (unit or "").split() if w in _SCALES), None)
    return Unit(currency=" ".join(sorted(rest)) or None, scale=scale, percent=percent)


def percent_of_difference(question: str, plans: list, combined: "Combined") -> str | None:
    """"... and what is that as a percentage of <one figure>": difference / that figure x 100, when the question names
    exactly one of the two parts' own row conditions after "percent of". None when the base cannot be told."""
    from docket.intelligence.tables.derive import _PERCENT_OF_RE, _side_named

    if combined.kind != "difference" or combined.value is None or len(combined.parts) != 2 or len(plans) != 2:
        return None
    found = _PERCENT_OF_RE.search(fold(question).rstrip("?. "))
    if found is None:
        return None
    named = [_side_named(found.group(1), plan) for plan in plans]
    if named.count(True) != 1:
        return None
    index = named.index(True)
    try:
        base, _ = scalar(combined.parts[index])
    except Refusal:
        return None
    if base == 0:
        return None
    percent = (combined.value / base * 100).quantize(Decimal("0.01"))
    return (f"as a percentage of the {'first' if index == 0 else 'second'} figure ({format(base, 'f')}) the difference is "
            f"{percent}% ({format(combined.value, 'f')} / {format(base, 'f')} x 100, computed by Docket)")
