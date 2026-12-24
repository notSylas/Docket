"""From a question to a deterministic table result (flag-gated, experimental).

1. Candidate tables are those whose rows the ordinary search just retrieved,
   within the question's scope.
2. One model call proposes an operation plan from the table headings and a few
   sample values. It never supplies a result.
3. The plan is validated, checked against the question, executed by the engine,
   and checked for a second table that could equally be meant.
4. The answer text is built from the result.

`run` returns one of: ``answered`` (a result, labelled with its verification),
``limitation`` (the request is clear but the data cannot support a reliable
figure, or, with the numeric contract on, a numeric request that did not compute: see `tables.contract`),
``fallback`` (no operation could be settled: the ordinary path should
answer, claiming no verification) or ``not_applicable`` (no table involved).
"""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal
from collections.abc import Iterable
from dataclasses import dataclass, field

from docket.inference.providers.gateway import InferenceError
from docket.knowledge.retrieval.resolver import ResolvedEvidence
from docket.intelligence.tables.plan_schema import plan_json_schema
from docket.prompts.query import TABLE_COMBINE_NOTE, TABLE_PLAN_NONE_RULE_COMBINE, TABLE_PERIOD_COMBINE_NOTE, TABLE_PLAN_SYSTEM_PROMPT, table_plan_prompt
from docket.intelligence.tables import contract, requirements, scope
from docket.intelligence.tables.adjust import select_as_of
from docket.intelligence.tables.answer import render, render_alternatives, render_combined, render_limitation
from docket.intelligence.tables import agreement
from docket.intelligence.tables import combine as combine_module
from docket.intelligence.tables import totals as totals_module
from docket.intelligence.tables import labels as labels_module
from docket.intelligence.tables import rounding as rounding_module
from docket.intelligence.tables.derive import percent_note
from docket.intelligence.tables.entities import requested_entity
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables import periods
from docket.intelligence.tables import period_scope
from docket.intelligence.tables.relevance import heading_terms, phrase_bonus, rank_scores, table_terms, table_texts
from docket.intelligence.tables.plan import Aggregate, ColumnsSum, Count, GroupBy, Lookup, Pairwise, RowAggregate, Select, parse_plan, plan_columns, plan_filters
from docket.intelligence.tables.question import (
    _column_values, _forms, _grounded, _words, _amounts, check_only_table, check_plan, check_result, fold, merge_parent_filters, normalize_plan,
    orient_change,
    bind_value_columns,
    drop_invented_extremum_filters,
    identity_extremum,
    unknown_plan_columns,
    numeric_constraints, bind_value, selected_row_text, inherited_years, caption_text)
from docket.intelligence.tables.units import cell_text, describe_row, is_label_column, parse_amount

from docket.intelligence.query import injection  # noqa: E402

logger = logging.getLogger(__name__)

MULTIPLE_READINGS_NOTE = (
    "\nIf the question could mean more than one column (for example two different annual figures for the same year) "
    "or the label it names is marked as being on several rows, do not pick one: name every such column in `columns` "
    "(lookup) or use `filter` for every such row. Never choose a filter value the question does not name."
)
_MAX_VALUES = 12
_SAMPLE_ROWS = 3
_MAX_TEXT = 60
_RAW_LIMIT = 800


@dataclass
class TableOutcome:
    status: str  # "answered", "limitation", "fallback" or "not_applicable"
    record: dict = field(default_factory=dict)
    answer: str | None = None
    evidence: list[ResolvedEvidence] = field(default_factory=list)
    document: str | None = None  # file name of the table the plan chose, when one was chosen


def _short(text: str, limit: int = _MAX_TEXT) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _with_parent(row: dict, cell: dict, column: dict) -> str:
    """A row label with the section it sits under ("Parent: / Label"); any other value as it is."""
    text = cell_text(cell)
    parents = (row.get("context") or {}).get("path")
    if parents and is_label_column(column) and text.strip():
        return " / ".join([*parents, text])
    return text


_MAX_LABELS = 80  # a nested table's row labels are listed in full up to this many
_MAX_DETAILED_COLUMNS = 40
_MAX_NAMED_COLUMNS = 200


def _units_line(table: dict) -> str | None:
    """The unit text a sheet prints above its headings ("(Thousand Megawatthours)"), if any."""
    texts = []
    for item in table.get("preamble") or []:
        cells = item.get("cells") if isinstance(item, dict) else None
        texts += [v.strip() for v in (cells or {}).values() if isinstance(v, str) and v.strip()]
    return "; ".join(dict.fromkeys(texts))[:200] or None


def _grouped(table: dict, column: dict, distinct: list[str], question: str = "") -> tuple[list[str], str] | None:
    """The row labels of a table whose sections have long headings, each heading stated once; None when the
    sections are short enough to repeat in every row."""
    sections: dict[str, list[str]] = {}
    for row in table["rows"]:
        path = (row.get("context") or {}).get("path") or []
        cell = next((c for c in row["cells"] if c["column_id"] == column["id"]), None)
        text = cell_text(cell).strip() if cell else ""
        if text and row.get("role") not in ("section", "subheading"):
            sections.setdefault(" / ".join(path), []).append(text)
    named = [k for k in sections if k]
    if len(named) < 1 or max((len(k) for k in named), default=0) < 60:
        return None
    asked = set(re.findall(r"[a-z0-9]+", question.lower()))

    def overlap(heading: str) -> float:  # the section whose heading best matches the question's words comes first
        words = set(re.findall(r"[a-z0-9]+", heading.lower()))
        return (len(asked & words) - 0.5 * len(words - asked)) if words else 0.0

    ordered = dict(sorted(sections.items(), key=lambda kv: -overlap(kv[0])))
    example = next(f"{k} / {v[0]}" for k, v in ordered.items() if k)
    example = " ".join(example.split())
    out = []
    for heading, labels in ordered.items():
        head = f'section "{" ".join(heading.split())}"' if heading else "no section"
        out.append(f"    {head}: " + ", ".join(f'"{" ".join(x.split())}"' for x in dict.fromkeys(labels)))
    return out, example


def _matching_labels(table: dict, question: str, limit: int = 8) -> list[str]:
    """Row labels (with their section) that share a rare word with the question, with how many rows carry each: a wide
    sheet lists only a few example labels, so the row the question names would otherwise never be shown."""
    words = {w for w in re.findall(r"[a-z]{4,}", question.lower())} - {"what", "were", "was", "that", "this", "with", "from", "table", "total"}
    if not words:
        return []
    def texts(col: dict) -> int:
        return sum(1 for r in table["rows"] for c in r["cells"]
                   if c["column_id"] == col["id"] and cell_text(c).strip() and parse_amount(cell_text(c)) is None)
    column = max(table["columns"][:4], key=texts, default=None)
    if column is None or texts(column) == 0:
        return []
    found: dict[str, list[str]] = {}
    for r in table["rows"]:
        if r.get("role") in ("section", "subheading"):
            continue
        for c in r["cells"]:
            if c["column_id"] == column["id"] and cell_text(c).strip():
                found.setdefault(_with_parent(r, c, column), []).append(str(r["locator"].get("row", r["locator"].get("record", "?"))))
    freq = {w: sum(1 for k in found if w in re.findall(r"[a-z]{4,}", k.lower())) for w in words}
    scored = []
    for label, rows in found.items():
        hit = [w for w in words if w in re.findall(r"[a-z]{4,}", label.lower()) and 0 < freq[w] <= 6]
        if hit:
            scored.append((-sum(1 / freq[w] for w in hit), label, rows))
    scored.sort(key=lambda t: t[:2])
    return [f'"{_short(label, 200)}" ({"on " + str(len(rows)) + " different rows: " + ", ".join(rows[:4]) if len(rows) > 1 else "row " + rows[0]})'
            for _, label, rows in scored[:limit]]


_SUPERLATIVE_OPERATIONS = {
    "high": frozenset({"max", "row_max", "group", "difference", "compare", "extremum_lookup"}),
    "low": frozenset({"min", "row_min", "group", "difference", "compare", "extremum_lookup"}),
}


def _offered_operations(question: str) -> frozenset[str] | None:
    """The operations the planner may write for this question. A question that asks for the highest or lowest figure is never
    answered by reading one stored cell, so `lookup` and `filter` are not offered; other questions are not restricted."""
    from docket.intelligence.tables.question import operation_intent

    return _SUPERLATIVE_OPERATIONS.get(operation_intent(question) or "")


def _without_other_years(question: str, found: list) -> list:
    """Tables whose own period column establishes ONE calendar year that is not any year the question names are not offered
    to the planner while another table remains: a question about 2025 cannot be planned across a 2023 file. A table that
    establishes no year (or the question names none) is never dropped, so nothing is lost on doubt."""
    from docket.intelligence.tables.question import _file_years

    asked = set(re.findall(r"\b(?:19|20)\d{2}\b", question))
    if not asked:
        return found
    kept = []
    for item in found:
        years = _file_years(item[2], item[3])
        if not years or years & asked:
            kept.append(item)
    return kept or found


def _column_holds(table: dict, column: str, value: str) -> bool:
    target = next((c for c in table["columns"] if fold(c["name"]) == fold(column)), None)
    return target is not None and any(fold(cell_text(c)) == fold(value) for r in table["rows"] for c in r["cells"] if c["column_id"] == target["id"])


def rebind_row_filters(plan, table: dict):
    """A filter whose "column" is not a column of the table but whose column AND value both repeat one printed row name is a
    row-name filter written into the wrong slot; it is moved to the table's row-name column. The value must be a row name
    exactly as printed (path included), so nothing is invented and every later check still applies."""
    if not getattr(plan, "filters", None):
        return plan
    names = {fold(c["name"]) for c in table["columns"]}
    label = next((c for c in table["columns"] if is_label_column(c)), None)
    if label is None:
        return plan
    printed = {fold(_with_parent(r, c, label)) for r in table["rows"] for c in r["cells"] if c["column_id"] == label["id"]}
    fixed, changed = [], False
    for f in plan.filters:
        if f.op == "eq" and f.value is not None and fold(f.column) not in names and fold(f.column) == fold(f.value) and fold(f.value) in printed:
            fixed.append(f.model_copy(update={"column": label["name"]}))
            changed = True
        elif (f.op == "eq" and f.value is not None and fold(f.column) in names and fold(f.column) != fold(label["name"])
              and fold(f.value) in printed and not _column_holds(table, f.column, f.value)):
            # a row name written against a figure column that never holds it, while the row-name column prints it exactly:
            # the column is the planner's slip, the value is exact, so only the slot changes
            fixed.append(f.model_copy(update={"column": label["name"]}))
            changed = True
        else:
            fixed.append(f)
    return plan.model_copy(update={"filters": fixed}) if changed else plan


PRESENTATION_OVERRIDE: str | None = None  # evaluation harness only; production selects it through `TableQuery(source_bound=...)`


def _role_note(column: dict, table: dict) -> str:
    """Source-bound presentation: what the column is FOR, so a row name is not used as a column and a figure column is not filtered."""
    if column.get("label_column") is False:
        return ""
    if is_label_column(column):
        return " [ROW NAMES: the only column whose values name rows; a row filter uses THIS column name and ONE of these names exactly; never ask for it as a figure]"
    cells = [c for r in table["rows"] for c in r["cells"] if c["column_id"] == column["id"] and cell_text(c).strip()]
    if cells and sum(parse_amount(cell_text(c)) is not None for c in cells) * 2 >= len(cells):
        return " [FIGURES: ask for this column by name in \"columns\"/\"column\"; never filter on it]"
    return ""


def describe(alias: str, record: dict, table: dict, question: str = "", *, expose_repeats: bool = False,
             matching_labels: bool = False, source_bound: bool = False) -> str:
    """What the planner is shown of one table: exact names (never shortened, so they can be copied), the row
    labels of a sectioned table in full, a few values, no totals."""
    sheet = f', sheet "{table["sheet"]}"' if table.get("sheet") else ""
    source_bound = source_bound or PRESENTATION_OVERRIDE == "source_bound"
    lines = [f'{alias}: file "{record["identity"]["file_name"]}"{sheet}, {len(table["rows"])} rows']
    units = _units_line(table)
    if units:
        lines.append(f"  units as printed: {units}")
    nested = any(r.get("context") for r in table["rows"])
    columns = table["columns"]
    for column in columns[:_MAX_DETAILED_COLUMNS]:
        values = [
            _with_parent(r, c, column) if nested else cell_text(c)
            for r in table["rows"] for c in r["cells"] if c["column_id"] == column["id"]
        ]
        distinct = list(dict.fromkeys(v for v in values if v.strip()))
        if expose_repeats and is_label_column(column):
            # a label that occurs on several rows with the same parent (or none) is NOT one row: say so, with the rows
            places: dict[str, list[str]] = {}
            for r in table["rows"]:
                for c in r["cells"]:
                    if c["column_id"] == column["id"] and r.get("role") not in ("section", "subheading"):
                        loc = r["locator"]
                        places.setdefault(_with_parent(r, c, column) if nested else cell_text(c), []).append(
                            str(loc.get("row", loc.get("record", r.get("index", "?")))))
            marked = [f"{v} (this label is on {len(places[v])} different rows: {', '.join(places[v][:6])}; the question must say which)"
                      if len(places.get(v, [])) > 1 else v for v in distinct]
            if marked != distinct:
                words = [v for v in marked if parse_amount(v) is None]
                lines.append(f'  column "{" ".join(str(column["name"]).split())}"' + (_role_note(column, table) if source_bound else "")
                             + ": values " + ", ".join(f'"{_short(v, 300)}"' for v in marked))
                continue
        words = [v for v in distinct if parse_amount(v) is None]
        labels = nested and is_label_column(column)
        if column.get("label_column") is False:  # a line-number column: numbers that count rows, not a name to filter on
            lines.append(f'  column "{" ".join(str(column["name"]).split())}": line numbers 1, 2, 3 ...; never use them in a filter')
            continue
        limit = 260 if labels else _MAX_TEXT  # a "Parent / Label" name is kept whole
        line = f'  column "{" ".join(str(column["name"]).split())}"' + (_role_note(column, table) if source_bound else "")
        groups = _grouped(table, column, distinct, question) if labels and words and len(words) == len(distinct) <= _MAX_LABELS else None
        if groups:
            lines.append(line + ": row names, grouped under the section heading they sit below")
            lines += groups[0]
            lines.append(f'    a row inside a section is named with its whole heading, " / ", then its label, e.g. "{groups[1]}"')
            continue
        if words and len(words) == len(distinct) <= (_MAX_LABELS if labels else _MAX_VALUES):
            line += ": values " + ", ".join(f'"{_short(v, limit)}"' for v in distinct)
        else:
            line += ": for example " + ", ".join(f'"{_short(v, limit)}"' for v in distinct[:_SAMPLE_ROWS])
        lines.append(line)
    if matching_labels:
        named = _matching_labels(table, question)
        if named:
            lines.append("  row labels sharing a word with the question: " + "; ".join(named))
    rest = columns[_MAX_DETAILED_COLUMNS:_MAX_NAMED_COLUMNS]
    if rest:
        lines.append("  more columns (names only): " + ", ".join(f'"{" ".join(str(c["name"]).split())}"' for c in rest))
    if len(columns) > _MAX_NAMED_COLUMNS:
        lines.append(f"  ({len(columns) - _MAX_NAMED_COLUMNS} further columns not shown)")
    if nested:
        lines.append('  a row listed as "Parent / Label" is the row Label under the section Parent; name it that way')
    return "\n".join(lines)


def _with_combine_rule(prompt: str) -> str:
    """The base prompt's last rule sends ratios, percentages and several calculations to "none"; where `combine` is offered
    (recovery), those are planned as a combine and only what no operation can express stays "none"."""
    head, sep, _ = prompt.rpartition('- Use {"operation": "none"} for ratios')
    return head + TABLE_PLAN_NONE_RULE_COMBINE if sep else prompt


def _column_names(candidates) -> list[str]:
    """Every column name the planner is shown for the offered tables, exactly as listed (the typed candidate set)."""
    names: list[str] = []
    for _, _, table in candidates:
        for column in table["columns"][:_MAX_NAMED_COLUMNS]:
            name = " ".join(str(column["name"]).split())
            if name and name not in names and injection.sanitize(name)[0] == name:
                names.append(name)
    return names


def _plan_schema(tables: int) -> dict:
    flt = {
        "type": "object",
        "properties": {
            "column": {"type": "string"}, "op": {"enum": ["eq", "ne", "gt", "gte", "lt", "lte", "in"]},
            "value": {"type": "string"}, "values": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["column", "op"],
    }
    filters = {"type": "array", "items": flt}
    side = {"type": "object", "properties": {"filters": filters, "column": {"type": "string"}}, "required": ["column"]}
    return {
        "type": "object",
        "properties": {
            "operation": {"enum": ["lookup", "filter", "sum", "average", "min", "max", "row_sum", "row_average", "row_min", "row_max", "count",
                                   "difference", "compare", "none"]},
            "table": {"enum": [f"T{n}" for n in range(1, max(tables, 1) + 1)]},
            "filters": filters, "columns": {"type": "array", "items": {"type": "string"}},
            "column": {"type": "string"}, "left": side, "right": side,
        },
        "required": ["operation"],
    }


class _AlternativesMixin:
    """Presenting every independently supported reading, never choosing one (flag `table_alternatives`).

    Two situations, both after the normal checks refused the one plan the planner proposed:
    - source-derived category: the planner picked a value of a category column (a department, a statement) that the
      question does not name, and the question's own conditions hold for several of that column's values;
    - source versions: the same plan is valid on more than one authorized table (e.g. two editions of a document) and the
      question does not say which.
    Every alternative is a complete plan that passes the same checks and the engine; one failing alternative withdraws
    the whole presentation (the original refusal stands). Nothing is combined, averaged or chosen."""

    def _alternatives_for(self, question, refusal, plan, chosen, records, allowed, name_hints):
        if refusal.code == "ambiguous_table" and getattr(refusal, "rival_tables", None):
            return self._version_alternatives(question, plan, chosen, refusal.rival_tables, allowed, records)
        if refusal.code == "ambiguous_row" and isinstance(plan, Lookup) and 2 <= len(refusal.details.get("row_ids") or []) <= _MAX_ALTERNATIVES:
            return self._row_alternatives(question, plan, chosen, refusal.details["row_ids"], allowed, records)
        if refusal.code == "plan_mismatch" and refusal.details.get("ungrounded"):
            return self._category_alternatives(question, refusal, plan, chosen, allowed, records)
        return None

    def _run_plan(self, plan, question, version_id, record, table, allowed, records, *, derived=frozenset()):
        check_plan(plan, question, record, table, wide_superlatives=self._wide_superlatives,
                   context=self._context(version_id, table, allowed), heading_min_run=self._heading_min_run,
                   source_grounding=self._source_grounding, derived_columns=derived, period_binding=self._period_binding,
                   temporal_normalization=self._temporal_normalization)
        result = self._engine.execute(plan, allowed, records=records, question=question)
        check_result(result, question, record, table, absence_guard=True)
        return result

    def _period_alternatives(self, question, refusal, plan, chosen, records, allowed):
        """A question that does not tell the files of one series apart: it names no year ("August revenue"), or names one that
        several files hold (actual and forecast). Every figure, each under its file. Never a choice."""
        rivals = getattr(refusal, "rival_tables", [])
        if refusal.code != "ambiguous_table" or not rivals or len(rivals) > _MAX_VERSION_RIVALS:
            return None
        asked = periods.asked_years(question)
        if periods.year_wording(question) and not asked:
            return None
        if asked:  # a year is named: every file must be shown to hold exactly that year, so only the scenario differs
            values = [t for f in plan_filters(plan) if f.op in ("eq", "in") for t in f.texts]
            if len(asked) != 1 or any(periods.period_years(r, t, values) != asked for _v, r, t in (chosen, *rivals)):
                return None
        if isinstance(plan, Pairwise) or re.search(r"\b(?:compar\w*|versus|vs|than)\b", question.casefold()):
            return None
        if any(periods.series(record) != periods.series(chosen[1]) for _v, record, _t in rivals):
            return None
        results = []
        for version_id, record, table in (chosen, *rivals):
            names = _column_map(plan_columns(plan), [c["name"] for c in table["columns"]])
            if names is None:
                return None
            data = plan.model_dump()
            data["table"] = table["id"]
            _rename_columns(data, names)
            results.append((record["identity"]["file_name"] + (f" ({table['sheet']})" if table.get("sheet") else ""),
                            self._run_plan(parse_plan(data), question, version_id, record, table, allowed, records)))
        results.sort(key=lambda item: item[0])
        return "source_versions", results

    def _version_alternatives(self, question, plan, chosen, rivals, allowed, records):
        tables = [chosen, *rivals][: _MAX_VERSION_RIVALS + 1]
        if len(rivals) > _MAX_VERSION_RIVALS:
            return None
        results = []
        for version_id, record, table in tables:
            alt = plan.model_copy(update={"table": table["id"]})
            results.append((record["identity"]["file_name"] + (f" ({table['sheet']})" if table.get("sheet") else ""),
                            self._run_plan(alt, question, version_id, record, table, allowed, records)))
        results.sort(key=lambda item: item[0])
        return "source_versions", results

    def _row_alternatives(self, question, plan, chosen, row_ids, allowed, records):
        """The named label is on several rows (the same line under different section headings): each stored row is one
        reading, named by the heading path the file itself gives it; the rows are bound by identity, not guessed."""
        version_id, record, table = chosen
        rows = {r["id"]: r for r in table["rows"]}
        label_column = max(table["columns"][:4], key=lambda col: sum(
            1 for r in table["rows"] for c in r["cells"] if c["column_id"] == col["id"] and cell_text(c).strip()
            and parse_amount(cell_text(c)) is None))
        results, labels = [], []
        for row_id in row_ids:
            row = rows.get(row_id)
            if row is None:
                return None
            where = " / ".join(x for x in [*((row.get("context") or {}).get("path") or []),
                                           *[cell_text(c).strip() for c in row["cells"] if c["column_id"] == label_column["id"]]] if x)
            where = f"{where} ({describe_row(row)})"
            bound = [f.model_copy(update={"row_ids": [row_id]}) if i == 0 else f for i, f in enumerate(plan.filters)]
            results.append((where, self._run_plan(plan.model_copy(update={"filters": bound}), question, version_id, record,
                                                  table, allowed, records)))
            labels.append(where)
        if len(set(labels)) != len(labels):
            return None  # the rows cannot be told apart by anything the file states
        return "source_rows", results

    def _category_alternatives(self, question, refusal, plan, chosen, allowed, records):
        column, text, op = refusal.details["ungrounded"]
        if op != "eq" or isinstance(plan, Pairwise) or fold(column) in _output_columns(plan):
            return None
        version_id, record, table = chosen
        values = _column_values(table, column)
        if not 2 <= len(values) <= _MAX_CATEGORY_VALUES or fold(text) not in {fold(v) for v in values}:
            return None
        if any(_AGGREGATE_VALUE.search(fold(v)) or parse_amount(v) is not None for v in values):
            return None  # a "Total"/"All" line or a numeric code among the values: not a set of parallel categories
        asked, asked_words, amounts = fold(question), _words(question), _amounts(question)
        if any(_grounded(v, asked, asked_words, amounts) for v in values):
            return None  # the question names one of this column's values: choosing another is the planner's mistake
        named_by_file = {w for w in _words(record["identity"]["file_name"].rsplit(".", 1)[0].replace("_", " ")) + _words(table.get("sheet") or "")}
        if any(_forms(w) & _forms(x) for w in asked_words if len(w) >= 4 and not _forms(w) & named_by_file for x in _words(text)):
            return None  # the question already names part of the planner's pick (a partial or misspelt name): not a free choice
        derived = frozenset({fold(column)})
        results = []
        for value in values:
            filters = [f.model_copy(update={"value": value}) if (fold(f.column) == fold(column) and f.op == "eq"
                       and fold(f.value or "") == fold(text)) else f for f in plan.filters]
            try:
                result = self._run_plan(plan.model_copy(update={"filters": filters}), question, version_id, record, table,
                                        allowed, records, derived=derived)
            except Refusal as skipped:
                if skipped.code in ("no_matching_row", "unknown_row"):
                    continue  # this value has no row under the question's other conditions: not a reading
                return None
            results.append((f"{' '.join(column.split())} is {value}", result))
        if not 2 <= len(results) <= _MAX_ALTERNATIVES or fold(text) not in {fold(v.split(" is ", 1)[1]) for v, _ in results}:
            return None
        return "source_categories", results


class TableQuery(_AlternativesMixin):
    def __init__(self, engine: TableEngine, gateway, *, model: str | None = None,
                 num_predict: int = 384, max_tables: int = 6,
                 wide_superlatives: bool = False, refuse_unmatched_filters: bool = False,
                 numeric_contract: bool = False, expose_repeats: bool = False,
                 single_word_heading: bool = False, typed_schema: bool = False, source_grounding: bool = False,
                 alternatives: bool = False, recovery: bool = False, combine: bool = False, source_bound: bool = False,
                 period_binding: bool = False, temporal_normalization: bool = False, physical_units: bool = False,
                 semantic_recovery: bool = False, validator_retry: bool = False, seed: int | None = None):
        self._seed = seed  # fixed sampling seed for the plan call (None = unseeded, the earlier behaviour)
        self._validator_retry = validator_retry  # ONE corrective re-plan after a refusal of the plan's ungrounded filter values (see `run`)
        self._temporal_normalization = temporal_normalization
        self._physical_units = physical_units
        self._semantic_recovery = semantic_recovery
        self._period_binding = period_binding  # month rows, fiscal years and actual/budget judged from printed text (`periods.py`)
        self._source_bound = source_bound  # the planner's table view names each column's role (row names / figures)
        self._recovery = recovery  # deterministic recovery of correct plans the checks wrongly refused (see `check_plan(relaxed)`)
        self._combine = combine  # the planner may propose several single-table parts combined by code (`combine.py`)
        self._alternatives = alternatives
        self._typed_schema = typed_schema
        self._source_grounding = source_grounding
        self._expose_repeats = expose_repeats
        self._heading_min_run = 1 if single_word_heading else None
        self._engine = engine
        self._gateway = gateway
        self._model = model
        self._num_predict = num_predict
        self._max_tables = max_tables
        self._wide_superlatives = wide_superlatives
        self._refuse_unmatched = refuse_unmatched_filters
        self._numeric_contract = numeric_contract

    def candidates(
        self, records: dict[str, dict], retrieved_chunk_ids: list[str], named_version_ids: Iterable[str],
        question: str = "", allowed: Iterable[str] = (),
    ) -> list[tuple[str, dict, dict]]:
        """Tables holding a retrieved passage, best ranked first; every table
        of a file the question names."""
        rank = {chunk_id: position for position, chunk_id in enumerate(retrieved_chunk_ids)}
        named = set(named_version_ids)
        found = []
        for version_id, record in records.items():
            for table in record["tables"]:
                best = min(
                    (rank[p] for row in table["rows"] for p in row["passages"] if p in rank),
                    default=None,
                )
                if best is None and version_id not in named:
                    continue
                found.append((len(rank) if best is None else best, version_id, record, table))
        if self._recovery:
            found = self._by_relevance(found, records, rank, question, set(allowed))
        numbers = set(re.findall(r"\btable\s+(\d+)\b", question.lower()))
        if numbers:
            permitted = set(allowed)
            for index, (_, version_id, _record, table) in enumerate(found):
                if version_id in named:  # "Table 6" in the question: the table captioned "Table 6." of a named file leads
                    printed = set(re.findall(r"\btable\s+(\d+)\b", " ".join(self._context(version_id, table, permitted)).lower()))
                    if numbers & printed:
                        found[index] = (-100, version_id, _record, table)
        found.sort(key=lambda item: item[0])
        if self._recovery:
            # one table of every document first (its best), so a question about several sources offers each of them
            seen: set[str] = set()
            first, rest = [], []
            for item in found:
                (rest if item[1] in seen else first).append(item)
                seen.add(item[1])
            found = first + rest
        if self._temporal_normalization:
            found = _without_other_years(question, found)
        return [item[1:] for item in found[: self._max_tables]]

    def _by_relevance(self, found, records, rank, question, permitted):
        """Recovery: every table of a document the question reaches (a retrieved passage, or a file it names) is a candidate, and
        the candidates are ordered by how many of the question's rare words the table itself carries (caption, headings, row
        labels), retrieval rank only breaking ties. A document of many tables is otherwise represented by whichever tables
        happened to hold a retrieved passage, and the table that answers may hold none. A table printed as "Table N" in the
        question keeps its lead (set by the caller after this)."""
        reached = {version_id for _, version_id, _, _ in found}
        have = {table["id"] for _, _, _, table in found}
        pool = list(found)
        for version_id in reached:
            record = records.get(version_id)
            if not record:
                continue
            for table in record["tables"]:
                if table["id"] not in have:
                    pool.append((len(rank), version_id, record, table))
        if len(pool) <= 1:
            return pool
        captions = [self._context(version_id, table, permitted) for _, version_id, _, table in pool]
        terms = [table_terms(table, lines) for (_, _, _, table), lines in zip(pool, captions)]
        relevance = rank_scores(question, terms, [heading_terms(table) for _, _, _, table in pool])
        relevance = [r + phrase_bonus(question, table_texts(table, lines)) for r, ((_, _, _, table), lines) in zip(relevance, zip(pool, captions))]
        top = max(relevance) or 1.0
        scored = []
        for (best, version_id, record, table), score in zip(pool, relevance):
            retrieved = 0.0 if best >= len(rank) else 0.25 * (1 - best / max(len(rank), 1))
            scored.append((-(score / top + retrieved), version_id, record, table))
        return scored

    def _plan_call(self, question: str, candidates: list[tuple[str, dict, dict]], feedback: str | None = None) -> str:
        options: dict = {
            "options": {"temperature": 0.0, **({"seed": self._seed} if self._seed is not None else {}), "num_predict": self._num_predict},
            "think": False,
            # the operation, the table label and the filter operator can only be ones that exist (Ollama enforces it)
            "format": (plan_json_schema(len(candidates), combine=self._combine, period_combines=self._period_binding,
                                       operations=_offered_operations(question),
                                       columns=_column_names(candidates) if self._recovery and self._typed_schema else None) if self._typed_schema or self._combine
                       else _plan_schema(len(candidates))),
        }
        if self._model:
            options["model"] = self._model
        described = []
        for n, (version_id, record, table) in enumerate(candidates, 1):
            text = describe(f"T{n}", record, table, question, expose_repeats=self._expose_repeats,
                            matching_labels=self._alternatives, source_bound=self._source_bound)
            caption = [c for c in self._context(version_id, table, {version_id}) if c.strip()][:3]
            if caption:  # the printed title and headings above the table ("Table 6. Real ... Percent Change ...")
                head, _, rest = text.partition("\n")
                text = "\n".join([head, "  printed above the table: " + " | ".join(_short(c, 200) for c in caption), rest])
            described.append(injection.sanitize(text)[0])  # INT-07: instruction-like text in a heading, caption or cell is not shown
        return self._gateway.generate(
            system=(_with_combine_rule(TABLE_PLAN_SYSTEM_PROMPT) if self._combine and self._recovery else TABLE_PLAN_SYSTEM_PROMPT) + (MULTIPLE_READINGS_NOTE if self._alternatives else "")
            + ((TABLE_PERIOD_COMBINE_NOTE if self._period_binding else TABLE_COMBINE_NOTE) if self._combine else ""),
            prompt=table_plan_prompt(question, described) + (retry_feedback(feedback) if feedback else ""), **options
        ) or ""

    def _context(self, version_id: str, table: dict, allowed: set[str]) -> tuple[str, ...]:
        """Caption lines stored with the table (authorized versions only); none from an engine that has no store."""
        reader = getattr(self._engine, "table_context", None)
        return tuple(reader(version_id, table, allowed)) if reader else ()

    @staticmethod
    def _structural_part_of_whole(kind: str, results: list, chosen_parts: list) -> str | None:
        """For a "percent of": the table's own arithmetic proof that the first figure is part of the second (see
        `totals.part_of_printed_total`); only when both figures are single cells of one column of one table."""
        if kind != "percent_of" or len(results) != 2 or len({c[2]["id"] for c in chosen_parts}) != 1:
            return None
        a, b = results
        if a.operation != "lookup" or b.operation != "lookup" or len(a.operands) != 1 or len(b.operands) != 1:
            return None
        oa, ob = a.operands[0], b.operands[0]
        if oa.column_id != ob.column_id or a.verification != "verified" or b.verification != "verified":
            return None
        return totals_module.part_of_printed_total(chosen_parts[0][2], oa.row_id, ob.row_id, oa.column_id)

    def _run_combine(self, question, data, candidates, records, allowed, name_hints, record) -> "TableOutcome":
        """The planner's `combine` plan: validate each part against its own table, run each on the engine, combine."""
        kind = str(data.get("combine"))
        raw_parts = data.get("parts")
        if kind not in combine_module.COMBINES or not isinstance(raw_parts, list) or not 2 <= len(raw_parts) <= combine_module.MAX_PARTS:
            raise Refusal("invalid_plan", "the combined plan is not valid")
        if kind in combine_module.PERIOD_COMBINES and not self._period_binding:
            raise Refusal("invalid_plan", "the combined plan is not valid")
        if not combine_module.words_support(kind, question):
            raise Refusal("plan_mismatch", f"the question does not ask for a {kind.replace('_', ' ')} of two figures")
        aliases = {f"T{n}": item for n, item in enumerate(candidates, 1)}
        parts, chosen_parts = [], []
        for item in raw_parts:
            chosen = aliases.get(str(item.get("table"))) if isinstance(item, dict) else None
            if chosen is None or item.get("operation") in ("none", "combine"):
                raise Refusal("unknown_table", "a part of the combined plan names no table that was offered")
            plan = parse_plan({**item, "table": chosen[2]["id"]})
            if plan.operation not in ("lookup", "sum", "average", "min", "max", "row_sum", "row_average", "row_min", "row_max", "count",
                                      "difference", "columns_sum") and not (plan.operation == "group" and plan.pick != "all"):
                raise Refusal("unsupported", "each part of a combined calculation must resolve to one figure")
            from docket.intelligence.tables.question import check_operation_intent, operation_intent

            # A part is one figure of a composed calculation: "how many more passengers in the busiest month than the quietest" is a
            # count-shaped question whose parts are a maximum and a minimum. Only an aggregate the question does not ask for at all (an
            # average for a total, a total for an average) is still refused on a part.
            if not (self._recovery and kind in ("difference", "compare", "ratio", "percent_of", "percent_change")
                    and operation_intent(question) in ("count", "high", "low")):
                check_operation_intent(plan, question)
            plan, normalized = normalize_plan(plan, question, chosen[2])
            if self._recovery or self._period_binding:
                plan = rebind_row_filters(plan, chosen[2])
            if normalized and not plan_filters(plan):
                raise Refusal("plan_mismatch", f"the filter value {normalized[0]['value']!r} is not in the question")
            plan, _ = merge_parent_filters(plan, chosen[2])
            parts.append(plan)
            chosen_parts.append(chosen)
        record["parts_plans"] = [p.model_dump() for p in parts]
        if len({json.dumps(p.model_dump(), sort_keys=True, default=str) for p in parts}) != len(parts):
            raise Refusal("unsupported", "two parts of the combined plan are the same operation")
        asked, asked_words, amounts = fold(question), _words(question), _amounts(question)
        names, headers, filters = [], [], []
        consumed_numbers: set = set()
        for plan, (version_id, table_record, table) in zip(parts, chosen_parts):
            from docket.intelligence.tables.entities import check_entity_plan
            from docket.intelligence.tables.question import _names, _header_text  # noqa: PLC0415 -- same module family

            check_entity_plan(question, table, plan_filters(plan))
            if self._period_binding and periods.scenario_conflicts(question, table_record, table):
                raise Refusal("plan_mismatch", f"a part reads {periods.scenario(table_record, table)} figures, which the question does not ask for")
            if self._temporal_normalization:
                from docket.intelligence.tables.temporal import validate_source_year

                validate_source_year(question, table_record, table, [v for f in plan_filters(plan) for v in f.texts])
            if self._period_binding:
                for named in plan_columns(plan):
                    why = periods.column_period_conflict(named, question)
                    if why:
                        raise Refusal("plan_mismatch", why)
            for f in plan_filters(plan):
                if self._period_binding and f.op == "in" and periods.month_list_incomplete(f.texts, question, periods.fiscal_start_of(table_record)):
                    raise Refusal("plan_mismatch", "the months listed are not exactly the months asked for")
                if self._temporal_normalization and f.op == "in" and periods.list_bound(f.texts, question):
                    continue
                for text in f.texts:
                    if self._temporal_normalization:
                        from docket.intelligence.tables.question import _file_years, _temporal_grounded

                        if _temporal_grounded(text, question, _file_years(table_record, table)):
                            continue
                        status, why = periods.bind_period(text, question, _file_years(table_record, table))
                        if status in ("contradictory", "ambiguous"):
                            raise Refusal("plan_mismatch", why, ungrounded=[f.column, text, f.op])
                    if self._period_binding and periods.row_label_grounded(text, question, tuple(f.texts)):
                        continue
                    if not _grounded(text, asked, asked_words, amounts, table, self._heading_min_run,
                                     _column_values(table, f.column) if self._source_grounding else None, True):
                        bound = bind_value(text, f, question, table, tuple(plan_columns(plan)))
                        if bound is None:
                            raise Refusal("plan_mismatch", f"the filter value {text!r} is not in the question",
                                          ungrounded=[f.column, text, f.op])
                        record.setdefault("bindings", []).append(bound.to_record())
                        consumed_numbers.update(bound.numbers)
            names += _names(table_record, table)
            headers.append(_header_text(plan, table))
            filters += plan_filters(plan)
        names_text = " | ".join(dict.fromkeys(fold(x) for _, r, t in chosen_parts for x in (
            r["identity"]["file_name"], t.get("sheet") or "") if x))
        context = " | ".join(caption_text(self._context(v, t, allowed), t) for v, _, t in chosen_parts)
        row_text = " | ".join(selected_row_text(plan, chosen[2]) for plan, chosen in zip(parts, chosen_parts))
        inherited = " | ".join(inherited_years(plan, chosen[2]) for plan, chosen in zip(parts, chosen_parts))
        row_years: set[str] = set()
        if self._period_binding:
            if all(periods.other_document_named(question, r, t) for _, r, t in chosen_parts):
                raise Refusal("plan_mismatch", "the question also asks about a written document, which these tables do not hold")
            wanted = periods.scenarios_asked(question)
            if len(wanted) > 1 and not wanted <= {periods.scenario(r, t) for _, r, t in chosen_parts}:
                raise Refusal("plan_mismatch", f"the question asks for {' and '.join(sorted(wanted))} figures; the plan does not read both")
            for plan, (_, r, t) in zip(parts, chosen_parts):
                values = [x for f in plan_filters(plan) if f.op in ("eq", "in") for x in f.texts]
                row_years |= periods.period_years(r, t, values)
                if periods.pair_conflict(question, r, t, values):
                    raise Refusal("plan_mismatch", "a part reads another year's month than the one asked")
        numeric_constraints(question, names, " | ".join(headers), filters, names_text, context, relaxed=True, row_text=row_text,
                            inherited=inherited, row_years=frozenset(row_years), consumed=frozenset(consumed_numbers))
        part_tables = {c[2]["id"] for c in chosen_parts}
        results, evidence = [], []
        for plan, chosen in zip(parts, chosen_parts):
            try:
                check_only_table(plan, question, chosen, records, frozenset(name_hints),
                                 captions=lambda v, t: self._context(v, t, allowed), period_binding=self._period_binding)
            except Refusal as refusal:
                rivals = {t["id"] for _, _, t in getattr(refusal, "rival_tables", [])}
                if refusal.code != "ambiguous_table" or not rivals or not rivals <= part_tables:
                    raise  # a rival that is not one of the other parts' own tables is a real ambiguity
            run_plan, set_aside = (totals_module.exclude(plan, chosen[2]) if self._recovery else (plan, []))
            if self._recovery:
                run_plan, relabelled = labels_module.resolve(run_plan, chosen[2], chosen[1])
                if relabelled or set_aside:
                    record.setdefault("normalized", []).extend([*set_aside, *relabelled])
            result = self._engine.execute(run_plan, allowed, records=records, figures=True, question=question,
                                          **({"as_of": found} if (found := select_as_of(question)) else {}))
            if set_aside:
                result.notes.append("Set aside the printed total line(s) " + ", ".join(repr(x["row"]) for x in set_aside)
                                    + " so that nothing is counted twice.")
            siblings = " | ".join(fold(t) for other in parts if other is not plan for f in plan_filters(other) for t in f.texts)
            check_result(result, question, chosen[1], chosen[2], absence_guard=self._alternatives, also_used=siblings)
            results.append(result)
            evidence += result.evidence
        if kind == "sum":  # adding a figure to itself, or to a total that already holds it, is double counting
            months = [[x for f in plan_filters(p) if f.op == "eq" for x in f.texts] for p in parts]
            if (len({c[2]["id"] for c in chosen_parts}) != len(chosen_parts)
                    or len({(c[1]["identity"]["content_hash"], c[2].get("sheet")) for c in chosen_parts}) != len(chosen_parts)
                    or any(len(m) != 1 or not periods.is_month(m[0]) for m in months) or len({fold(m[0]) for m in months}) != 1):
                raise Refusal("unsupported", "a sum across parts needs the same single month from different tables")
        if kind == "percent_change":  # the base is the period the question names first; else the earlier one, from the files
            keys = [periods.period_key(r, t, [x for f in plan_filters(p) if f.op == "eq" for x in f.texts])
                    for p, (_, r, t) in zip(parts, chosen_parts)]
            if None in keys and self._recovery:
                # the two figures are one row's columns for two periods ("Q1 2025", "Q2 2025"): the headings order them in time
                same_row = len({json.dumps([f.model_dump(exclude_none=True) for f in plan_filters(p)], sort_keys=True) for p in parts}) == 1
                columns = [list(getattr(p, "columns", None) or [getattr(p, "column", "")]) for p in parts]
                by_heading = [periods.column_period_key(c[0]) if len(c) == 1 else None for c in columns]
                if same_row and None not in by_heading and len({c[0] for c in columns}) == 2:
                    keys = by_heading
            if len(parts) != 2 or None in keys or keys[0] == keys[1]:
                raise Refusal("unsupported", "which figure comes first in time is not established")
            if (keys[0][1] == 0) != (keys[1][1] == 0):
                raise Refusal("unsupported", "the two figures are not of the same kind of period (a year and a month)")
            if periods.baseline_index(question, keys) == 1:
                results.reverse()
        if self._semantic_recovery and kind == "report" and re.search(r"\b(?:sum of|combined total|add together)\b", question, re.I):
            # A report cannot silently replace an explicitly requested calculation. Surface
            # dimensional incompatibility from the actual bound operands, without calculating.
            a, ua = combine_module.scalar(results[0])
            b, ub = combine_module.scalar(results[1])
            try:
                combine_module.align("sum", ua, ub, physical=self._physical_units)
            except Refusal as refusal:
                combined = combine_module.combine_results("report", question, results)
                combined.notes.append("The requested sum was not computed: " + refusal.message + ".")
            else:
                raise Refusal("incomplete_data", "the proposed report does not perform the requested sum")
        else:
            proof = self._structural_part_of_whole(kind, results, chosen_parts) if self._recovery else None
            combined = combine_module.combine_results(kind, question, results, physical=self._physical_units, part_of_whole=proof)
            if self._recovery:
                rounding_module.apply_combined(combined, question)
            if combined.unmet:  # asked for and not computed: the answer states it, and the record says the figure is absent
                combined.notes.append("No combined figure was computed.")
        derived = combine_module.percent_of_difference(question, parts, combined)
        if derived:
            combined.notes.append(derived)
        record.update(status="answered", answer_status="partial" if combined.unmet or any(r.answer_status == "partial" for r in results) else "complete", **combined.to_record())
        record["contract"] = contract.record_for(contract.COMPUTED, "executed by the table engine", numeric=True)
        unique = list({e.chunk_id: e for e in evidence}.values())
        outcome = TableOutcome("answered", record, render_combined(combined, units=self._period_binding), unique,
                               document=", ".join(dict.fromkeys(r.table["document"] for r in results)))
        requirements.qualify(outcome, question, results, [None] * len(results))
        return outcome

    def run(
        self, question: str, allowed_version_ids: Iterable[str], retrieved_chunk_ids: list[str],
        named_version_ids: Iterable[str] = (), name_hints: Iterable[str] = (),
    ) -> TableOutcome:
        """One plan, validated and executed by code. With `validator_retry`, a plan refused ONLY because its filter values are
        not in the question (the planner invented conditions) gets exactly one more plan proposal that is told the validator's
        own reason; the second plan meets every check again (the validator stays the authority) and nothing from the first plan
        is reused. Any other refusal is final: a terminal semantic failure is never retried for a better answer."""
        first = self._run_once(question, allowed_version_ids, retrieved_chunk_ids, named_version_ids, name_hints)
        feedback = retry_feedback_for(first) if getattr(self, "_validator_retry", False) else None
        if feedback is None:
            return first
        second = self._run_once(question, allowed_version_ids, retrieved_chunk_ids, named_version_ids, name_hints, feedback=feedback)
        second.record["validator_retry"] = {"generations": 1, "first_refusal": first.record.get("refusal"),
                                            "first_plan": first.record.get("plan"), "outcome": second.status}
        if second.status == "answered":
            return second
        first.record["validator_retry"] = {"generations": 1, "second_refusal": second.record.get("refusal"),
                                           "second_plan": second.record.get("plan"), "outcome": second.status}
        return first  # the original, safe refusal stands; the record shows the one extra generation

    def _run_once(
        self, question: str, allowed_version_ids: Iterable[str], retrieved_chunk_ids: list[str],
        named_version_ids: Iterable[str] = (), name_hints: Iterable[str] = (), feedback: str | None = None,
    ) -> TableOutcome:
        name_hints = tuple(name_hints)
        allowed = set(allowed_version_ids)
        records = self._engine.records(allowed)
        candidates = self.candidates(records, retrieved_chunk_ids, [*named_version_ids, *name_hints], question, allowed)
        if not candidates:
            return TableOutcome("not_applicable")
        record: dict = {"tables_offered": [t["id"] for _, _, t in candidates]}
        if self._recovery or self._temporal_normalization:
            for version_id, _record, offered in candidates:  # a table's own numbered caption can establish its year (`periods.caption_years`)
                offered.setdefault("caption_lines", tuple(self._context(version_id, offered, allowed)))
        document = None
        plan = None
        table = None
        entity_requested = False
        chosen = None
        try:
            entity_requested = any(requested_entity(question, item[2]) is not None for item in candidates)
            raw = self._plan_call(question, candidates, feedback) if feedback else self._plan_call(question, candidates)
            record["plan_raw"] = raw[:_RAW_LIMIT]
            data = _json(raw)
            chosen = None
            if self._combine and self._period_binding:
                # the planner wrote the nearer operation (a difference) for a question whose words ask for a percentage change:
                # the typed combine plan of the same two cells is run instead (otherwise `check_plan` refuses the mismatch)
                repaired, note = agreement.repair(data, question)
                if repaired is not None:
                    record.setdefault("normalized", []).append(note)
                    data = repaired
            if self._combine and isinstance(data, dict) and data.get("operation") == "combine":
                same = {json.dumps(x, sort_keys=True, default=str) for x in data.get("parts") or []}
                if len(same) == 1 and isinstance(data["parts"][0], dict):
                    data = data["parts"][0]  # the same operation twice is one operation: take the ordinary path
                elif entity_requested:
                    raise Refusal("entity_unresolved", "the explicit entity request cannot be split across several tables")
                else:
                    return self._run_combine(question, data, candidates, records, allowed, name_hints, record)
            if isinstance(data, dict) and data.get("operation") != "none":
                aliases = {f"T{n}": item for n, item in enumerate(candidates, 1)}
                chosen = aliases.get(str(data.get("table")))
                if chosen is None:
                    raise Refusal("unknown_table", "the plan names no table that was offered")
                data = {**data, "table": chosen[2]["id"]}
            plan = parse_plan(data if isinstance(data, dict) else raw)
            assert chosen is not None
            normalized_plan, normalized = normalize_plan(plan, question)
            if normalized:
                record["normalized"] = normalized
                if not plan_filters(normalized_plan):  # nothing the user asked for is left to select a row by
                    record["plan"] = plan.model_dump()
                    raise Refusal("plan_mismatch", f"the filter value {normalized[0]['value']!r} is not in the question")
                plan = normalized_plan
            _, table_record, table = chosen
            if self._alternatives:
                plan, completed = complete_truncated_values(plan, table)
                if completed:
                    record.setdefault("normalized", []).extend(completed)
            plan, oriented = orient_change(plan, question)
            if oriented:
                record.setdefault("normalized", []).append(oriented)
            plan, bound_values = bind_value_columns(plan, table)  # INT-07: "columns" Q1, Q2 that are values of the column Quarter
            if bound_values:
                record.setdefault("normalized", []).extend(bound_values)
            absent = unknown_plan_columns(plan, table)
            if absent:  # INT-07: say that the plan names columns the table does not have, before any wording check can blur it
                record["plan"] = plan.model_dump()
                raise Refusal("unknown_column", "the plan names columns the table does not have: " + ", ".join(repr(a) for a in absent[:4]))
            plan, identity = identity_extremum(plan, question, table)  # Q2: "which bidder is lowest" asked as a label-only extremum_lookup
            if identity:
                record.setdefault("normalized", []).extend(identity)
            plan, invented = drop_invented_extremum_filters(plan, question, table)  # INT-06
            if invented:
                record.setdefault("normalized", []).extend(invented)
            record["plan"] = plan.model_dump()
            if entity_requested and requested_entity(question, table) is None:
                raise Refusal("entity_mismatch", "the selected table does not bind the explicit entity constraint")
            document = table_record["identity"]["file_name"]
            if self._recovery or self._period_binding:
                moved = rebind_row_filters(plan, table)
                if moved is not plan:
                    record.setdefault("normalized", []).append({"action": "row_name_filter_moved_to_row_name_column"})
                    plan = moved
                    record["plan"] = plan.model_dump()
            if self._recovery:
                plan, merged = merge_parent_filters(plan, table)
                if merged:
                    record.setdefault("normalized", []).extend(merged)
                    record["plan"] = plan.model_dump()
            wide, widened = scope.widen(plan, question, table)  # INT-06: "over all three years" asks for every sibling column
            if widened is not None:
                try:  # only when the wider plan validates and runs; otherwise the checklist reports the narrower scope
                    check_plan(wide, question, table_record, table, wide_superlatives=self._wide_superlatives,
                               context=self._context(chosen[0], table, allowed), heading_min_run=self._heading_min_run,
                               source_grounding=self._source_grounding, relaxed=self._recovery, bindings=[],
                               period_binding=self._period_binding, temporal_normalization=self._temporal_normalization)
                    self._engine.execute(wide, allowed, records=records, question=question, **({"as_of": a} if (a := select_as_of(question)) else {}))
                except Refusal:
                    widened = None
                else:
                    plan = wide
                    record.setdefault("normalized", []).append(widened)
                    record["plan"] = plan.model_dump()
            double = period_scope.mixes_rollup_with_months(plan, table)
            if double and getattr(plan, "operation", None) in ("sum", "columns_sum", "average", "row_sum", "row_average"):
                raise Refusal("incomplete_data", "the plan reads " + ", ".join(double) + " together with month columns: a roll-up column already contains those months, so adding both counts them twice")
            span = period_scope.resolve(question, table, table_record)  # a multi-month period is read as ALL its months, or refused
            if span is not None and period_scope.touches_months(plan, table):
                record["period_scope"] = span.record()
                if span.problem:
                    raise Refusal(span.code or "incomplete_data", span.problem)
                plan, spanned, short = period_scope.adjust(plan, span, table, question)
                if short:
                    raise Refusal("incomplete_data", short)
                if spanned is not None:
                    check_plan(plan, question, table_record, table, wide_superlatives=self._wide_superlatives,
                               context=self._context(chosen[0], table, allowed), heading_min_run=self._heading_min_run,
                               source_grounding=self._source_grounding, relaxed=self._recovery, bindings=[],
                               period_binding=self._period_binding, temporal_normalization=self._temporal_normalization)
                    record.setdefault("normalized", []).append(spanned)
                    record["plan"] = plan.model_dump()
            bound: list = []
            check_plan(plan, question, table_record, table, wide_superlatives=self._wide_superlatives,
                       context=self._context(chosen[0], table, allowed), heading_min_run=self._heading_min_run,
                       source_grounding=self._source_grounding, relaxed=self._recovery, bindings=bound,
                       period_binding=self._period_binding, temporal_normalization=self._temporal_normalization)
            if bound:
                record["bindings"] = bound
            check_only_table(plan, question, chosen, records, frozenset(name_hints),
                             captions=lambda v, t: self._context(v, t, allowed), period_binding=self._period_binding)
            as_of = {"as_of": found} if (found := select_as_of(question)) else {}  # only when the question asks for a version
            run_plan, set_aside = (totals_module.exclude(plan, table) if self._recovery else (plan, []))
            if self._recovery:
                run_plan, relabelled = labels_module.resolve(run_plan, table, table_record)
                if relabelled:
                    record.setdefault("normalized", []).extend(relabelled)
            if set_aside:  # the plan reads every row and the table prints its own total: the total is not one of the rows asked about
                record.setdefault("normalized", []).extend(set_aside)
            result = self._engine.execute(run_plan, allowed, records=records, question=question, **as_of)
            if set_aside:
                result.notes.append("Set aside the printed total line(s) " + ", ".join(repr(x["row"]) for x in set_aside)
                                    + " so that nothing is counted twice; the figure is computed from the other rows.")
            if self._period_binding and result.operation == "lookup":
                try:  # read the cells as figures so that the answer states their unit; a cell that is no figure stays as printed
                    result = self._engine.execute(run_plan, allowed, records=records, figures=True, question=question, **as_of)
                except Refusal:
                    pass
            check_result(result, question, table_record, table, absence_guard=self._alternatives)
            if self._recovery:
                result = rounding_module.apply_result(result, question)
                derived = percent_note(result, question)
                if derived:
                    result.notes.append(derived)
            if self._alternatives:
                note = undefined_abbreviation_note(plan, table, self._context(chosen[0], table, allowed))
                if note:
                    result.notes.append(note)
        except Refusal as refusal:
            if (self._alternatives or self._period_binding) and plan is not None and chosen is not None and not entity_requested:
                found = None
                try:
                    found = (self._alternatives_for(question, refusal, plan, chosen, records, allowed, name_hints) if self._alternatives
                             else self._period_alternatives(question, refusal, plan, chosen, records, allowed))
                except Refusal:
                    found = None
                if found is not None:
                    kind, results = found
                    record.update(status="answered", outcome=kind, refusal_before=refusal.to_record())
                    first = results[0][1]
                    record.update(first.to_record())
                    record["alternatives"] = [{"label": label, **item.to_record()} for label, item in results]
                    record["contract"] = contract.record_for(contract.COMPUTED, "executed by the table engine", numeric=True)
                    evidence = list({e.chunk_id: e for _, item in results for e in item.evidence}.values())
                    return TableOutcome("answered", record, render_alternatives(kind, results, units=self._period_binding), evidence, document=document)
            numeric = contract.numeric_request(question, plan, table)
            if entity_requested and not refusal.is_limitation:
                record["refusal_before"] = refusal.to_record()
                refusal = Refusal("entity_unresolved", "the operation could not preserve the explicit entity constraint; "
                                  "no answer or absence claim can be established")
            if refusal.code in {"entity_unresolved", "ambiguous_entity", "entity_mismatch", "unauthorized"}:
                cls = contract.INVALID_PLAN
                record["contract"] = contract.record_for(cls, refusal.code, numeric=numeric, final=True)
                record.update(status="limitation", refusal=refusal.to_record())
                return TableOutcome("limitation", record, render_limitation(refusal, document), document=document)
            if (
                (self._refuse_unmatched or (self._numeric_contract and numeric))
                and refusal.code == "no_matching_row" and plan is not None and plan_filters(plan)
            ):
                # A valid lookup or calculation that picks out no row must not fall through to the ordinary text
                # path, which would answer from some unrelated row. Absence is stated only when the whole table was
                # read and checked; otherwise no figure can be given reliably.
                record["refusal_before"] = refusal.to_record()
                if refusal.details.get("table_complete"):
                    message = f"the table has no row matching the request ({refusal.message[len('no row has '):]})"
                else:
                    message = "no row matches the conditions proposed for this question, so no figure can be given reliably"
                refusal = Refusal("unsupported_filter", message)
            cls = contract.classify(refusal.code)
            if not refusal.is_limitation and not numeric:
                cls = contract.PROSE_FACT
            if self._numeric_contract and numeric and contract.misrouted(refusal, question, candidates, identity_aware=self._recovery):
                # Wrong routing, not a failed calculation: no offered table is what the question is about, so the
                # ordinary text path answers it (with its own citation checks); no table figure is claimed.
                record["contract"] = contract.record_for(
                    contract.PROSE_FACT, refusal.code, numeric=numeric, misrouted=True)
                record.update(status="fallback", refusal=refusal.to_record())
                return TableOutcome("fallback", record)
            record["contract"] = contract.record_for(cls, refusal.code, numeric=numeric)
            if refusal.code == "unsupported":
                # whether any offered table is what the question is about; the caller may answer from prose if not
                record["contract"]["engaged"] = any(contract.engages(question, t, r if self._recovery else None) for _, r, t in candidates)
            record.update(status="limitation" if refusal.is_limitation else "fallback",
                          refusal=refusal.to_record())
            if refusal.is_limitation:
                return TableOutcome("limitation", record, render_limitation(refusal, document), document=document)
            if self._numeric_contract and contract.stays_structured(refusal, question, plan, table):
                record.update(status="limitation")
                record["contract"]["final"] = True
                return TableOutcome("limitation", record, contract.render(cls, refusal, document), document=document)
            return TableOutcome("fallback", record)
        except InferenceError:
            raise  # a refused generation or a model outage is terminal: no other route may paper over it
        except Exception as exc:  # noqa: BLE001 -- this path must never fail a question
            logger.warning("table query failed; using the ordinary path", exc_info=True)
            refusal = Refusal("invalid_plan", "the table calculation failed unexpectedly")
            numeric = contract.numeric_request(question, plan, table)
            record.update(status="fallback", refusal={"code": "error", "message": type(exc).__name__})
            record["contract"] = contract.record_for(
                contract.INVALID_PLAN if numeric else contract.PROSE_FACT, "error", numeric=numeric)
            if entity_requested:
                refusal = Refusal("entity_unresolved", "the explicit entity request could not be executed reliably; "
                                  "no answer or absence claim can be established")
                record.update(status="limitation", refusal=refusal.to_record())
                record["contract"]["final"] = True
                return TableOutcome("limitation", record, render_limitation(refusal, document), document=document)
            if self._numeric_contract and numeric:
                record.update(status="limitation")
                record["contract"]["final"] = True
                return TableOutcome("limitation", record, contract.render(contract.INVALID_PLAN, refusal, document),
                                    document=document)
            return TableOutcome("fallback", record)
        record.update(status="answered", answer_status=result.answer_status, **result.to_record())
        record["contract"] = contract.record_for(contract.COMPUTED, "executed by the table engine", numeric=True)
        outcome = TableOutcome("answered", record, render(result, percents=_percent_cells(table) if self._period_binding else None, units=self._period_binding), result.evidence, document=document)
        requirements.qualify(outcome, question, [result], [table])
        return outcome


_RETRY_MAX_TEXT = 60


def retry_feedback_for(outcome: "TableOutcome") -> str | None:
    """The validator's reason for the one permitted re-plan, or None when the outcome is not eligible. Eligible: a plan the
    question-grounding check refused because filter values are not stated in the question (the reason names them). Never
    eligible: an answered outcome, a refusal about the table, the data, units or ambiguity, or a second attempt."""
    if outcome.status not in ("limitation", "fallback") or "validator_retry" in outcome.record:
        return None
    refusal = outcome.record.get("refusal") or {}
    ungrounded = refusal.get("ungrounded")
    if refusal.get("code") != "plan_mismatch" or not ungrounded or "period_status" in refusal:
        return None
    plan = outcome.record.get("plan") or {}
    column = str(ungrounded[0])
    values = [str(v) for f in plan.get("filters") or [] if isinstance(f, dict) and str(f.get("column")) == column
              for v in ([f.get("value")] if f.get("value") is not None else list(f.get("values") or []))]
    values = list(dict.fromkeys(v for v in values if v)) or [str(ungrounded[1])]
    shown = ", ".join(repr(injection.sanitize(v)[0][:_RETRY_MAX_TEXT]) for v in values[:6])
    return (f"filter values {shown} on column {column!r} are not stated in the question, so they cannot be used as conditions. "
            "Use a filter only with a value the question itself states.")


def retry_feedback(reason: str) -> str:
    return ("\n\nYour previous plan was rejected by the validator: " + reason + " If the question names no condition on a column, "
            "give no filter on it (every row is then read). Reply with one corrected JSON plan.\n\nJSON:")


_AGGREGATE_VALUE = re.compile(r"\b(?:total|totals|subtotal|all|overall|average|mean|median|other|unknown|unclassified)\b")
_MAX_ALTERNATIVES = 6
_MAX_CATEGORY_VALUES = 60
_MAX_VERSION_RIVALS = 4


def _percent_cells(table: dict) -> dict[tuple[str, str], str]:
    """(row id, column id) -> the percentage a cell shows, for cells the file formats as a percentage and stores as a fraction."""
    out = {}
    for row in table["rows"]:
        for cell in row["cells"]:
            derived = cell.get("derived") or {}
            if derived.get("percent") and "%" in str(cell.get("number_format") or ""):
                out[row["id"], cell["column_id"]] = f"{Decimal(derived['number']).normalize():,f}"
    return out


def _column_map(wanted: Iterable[str], held: list[str]) -> dict[str, str] | None:
    """Each wanted column in another table's spelling: the same name, else the only one that differs by a unit suffix on one
    side. None (no listing) when that is not unique, or both state different units ("Total (INR)" and "Total (USD)")."""
    out = {}
    for name in wanted:
        same = [h for h in held if fold(h) == fold(name)]
        near = same or [h for h in held if periods.heading(fold(h)) == periods.heading(fold(name))
                        and (periods.heading(fold(h)) == fold(h) or periods.heading(fold(name)) == fold(name))]
        if len(near) != 1:
            return None
        out[name] = near[0]
    return out


def _rename_columns(node: object, names: dict[str, str]) -> None:
    """Give a dumped plan another table's spelling of the same headings (a unit suffix may differ)."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "column" and isinstance(value, str):
                node[key] = names.get(value, value)
            elif key == "columns" and isinstance(value, list):
                node[key] = [names.get(v, v) for v in value]
            else:
                _rename_columns(value, names)
    elif isinstance(node, list):
        for item in node:
            _rename_columns(item, names)


def _output_columns(plan: object) -> set[str]:
    if isinstance(plan, (Lookup, Select, RowAggregate, ColumnsSum)):
        return {fold(c) for c in plan.columns}
    if isinstance(plan, (Aggregate, Count, GroupBy)) and plan.column:
        return {fold(plan.column)}
    return set()


_ABBREVIATION = re.compile(r"^[A-Z]{1,4}(?:[-/.][A-Z]{1,4})*$")
_KNOWN_CODES = frozenset({"USD", "GBP", "EUR", "JPY", "CAD", "AUD", "CHF", "CNY", "INR", "YTD", "QTD", "MTD", "FY", "NA", "ID", "TOTAL"})


def undefined_abbreviation_note(plan, table: dict, context: tuple[str, ...] = ()) -> str | None:
    """A column read through a heading that is only an abbreviation ("J-D"), when nothing printed with the table defines it:
    say so, and name the sibling columns whose headings are equally undefined. No definition is imported and no sibling
    value is read; the note only keeps the reading honest."""
    outputs = [c for c in _output_columns(plan)]
    heads = {fold(c["name"]): c["name"] for c in table["columns"]}
    chosen = [heads[o] for o in outputs if o in heads and _ABBREVIATION.match(" ".join(heads[o].split()))
              and len(heads[o].strip()) >= 2 and heads[o].strip().upper() not in _KNOWN_CODES]
    if not chosen:
        return None
    printed = " ".join(fold(c) for c in context)

    def defined(name: str) -> bool:  # printed with the table next to a definition marker: "J-D = ...", "(J-D)", "J-D means ..."
        a = re.escape(fold(name))
        return bool(re.search(rf"(?<![\w-]){a}(?![\w-])\s*(?:=|:|\u2014|\u2013| - | means | stands for | is )|\(\s*{a}\s*\)", printed))

    chosen = [c for c in chosen if not defined(c)]
    if not chosen:
        return None
    siblings = [c["name"] for c in table["columns"]
                if _ABBREVIATION.match(" ".join(str(c["name"]).split())) and c["name"] not in chosen
                and c["name"].strip().upper() not in _KNOWN_CODES and not defined(c["name"])][:8]
    text = (f"column {', '.join(repr(c) for c in chosen)} is named by an abbreviation that the file does not define, so what "
            "it measures is not stated in the source")
    if siblings:
        text += "; other columns with undefined abbreviations: " + ", ".join(siblings) + " (not read for this answer)"
    return text


def complete_truncated_values(plan, table: dict):
    """A filter value the planner copied from a shortened listing ("Married Individuals Filing Joint Returns and
    Surviving Spous…") is completed to the one stored value that begins with it; no match or several: unchanged."""
    if isinstance(plan, Pairwise):
        return plan, []
    notes, filters = [], []
    for item in plan.filters:
        value = item.value
        if item.op == "eq" and value and value.endswith("…"):
            prefix = fold(" ".join(value[:-1].split()))
            hits = [v for v in _column_values(table, item.column) if fold(v).startswith(prefix)]
            if len(hits) == 1:
                notes.append({"action": "completed_truncated_value", "column": item.column, "shown": value, "stored": hits[0]})
                item = item.model_copy(update={"value": hits[0]})
        filters.append(item)
    return (plan.model_copy(update={"filters": filters}) if notes else plan), notes


def _numeric_with_filters(plan: object) -> bool:
    """A calculation (sum, average, min, max, difference, compare) restricted by filters."""
    return isinstance(plan, (Aggregate, Pairwise)) and bool(plan_filters(plan))


def _json(raw: str) -> object:
    text = (raw or "").strip()
    start, end = text.find("{"), text.rfind("}")
    try:
        return json.loads(text[start : end + 1]) if 0 <= start < end else None
    except ValueError:
        return None
