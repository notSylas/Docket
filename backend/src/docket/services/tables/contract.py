"""The numerical execution contract: what becomes of a table question that does not compute.

Every table query ends in exactly one class, recorded as ``record["contract"] = {"class", "reason", ...}``:

``computed``          the engine executed a validated plan; the answer and its citations come from the result.
``unresolved_intent`` no supported operation was settled (plan "none", unsupported calculation, no table plan).
``invalid_plan``      the proposed plan did not parse, named no offered table or column, or did not match the question.
``ambiguous_data``    two rows, columns or tables could equally be meant.
``no_matching_record`` a valid plan picked out no row.
``damaged_source``    the table cannot be read reliably (unverified, incomplete, missing or malformed values, units).
``prose_fact``        the question is not a calculation over table values; ordinary retrieval may answer it.

Decision rule (`stays_structured`): when the contract is on and the question is NUMERIC, a request that did not
reach ``computed`` is final. It is answered by code with a plain-words limitation (no model call, no figure, no
citation, never counted as an answer) and does not fall through to text generation, which could invent a number
from retrieved chunks. A question is numeric when the plan operation is a count, sum, average, min, max, difference
or compare, or a lookup or filter of a column that holds numbers, or, with no plan, when its words ask for such a
figure ("how many", "total", "average", "difference", ...). Questions that merely contain numbers ("what does section 8
say after 30 days"), non-numeric lookups (a sector, a date added) and tables that do not apply keep falling back to
ordinary retrieval, flagged ``prose_fact``.
"""

from __future__ import annotations

import re

from docket.services.tables.errors import Refusal
from docket.services.tables.plan import Plan
from docket.services.tables.units import cell_text, fold, parse_amount

COMPUTED = "computed"
UNRESOLVED_INTENT = "unresolved_intent"
INVALID_PLAN = "invalid_plan"
AMBIGUOUS_DATA = "ambiguous_data"
NO_MATCHING_RECORD = "no_matching_record"
DAMAGED_SOURCE = "damaged_source"
PROSE_FACT = "prose_fact"
CLASSES = (COMPUTED, UNRESOLVED_INTENT, INVALID_PLAN, AMBIGUOUS_DATA, NO_MATCHING_RECORD, DAMAGED_SOURCE, PROSE_FACT)

_BY_CODE = {
    "unsupported": UNRESOLVED_INTENT,
    "invalid_plan": INVALID_PLAN, "unknown_table": INVALID_PLAN, "unknown_column": INVALID_PLAN,
    "plan_mismatch": INVALID_PLAN, "error": INVALID_PLAN,
    "ambiguous_row": AMBIGUOUS_DATA, "ambiguous_column": AMBIGUOUS_DATA, "ambiguous_table": AMBIGUOUS_DATA,
    "no_matching_row": NO_MATCHING_RECORD, "unsupported_filter": NO_MATCHING_RECORD,
}
_NUMERIC_OPERATIONS = frozenset({"count", "sum", "average", "min", "max", "difference", "compare"})
_NUMERIC_QUESTION_RE = re.compile(
    r"\b(?:how many|how much|count of|number of|total|totals|sum of|average|mean|median|difference|"
    r"highest|lowest|largest|smallest|maximum|minimum|percent(?:age)?|ratio|growth)\b"
)
_LEAD = {
    UNRESOLVED_INTENT: "this question could not be turned into a supported table operation",
    INVALID_PLAN: "the operation proposed for this question did not match the question or the table",
    AMBIGUOUS_DATA: "the table does not say which data is meant",
    DAMAGED_SOURCE: "the table cannot be read reliably",
    NO_MATCHING_RECORD: "no row matches the request",
}


def classify(code: str) -> str:
    """The contract class of a refusal code (damaged source for any other limitation)."""
    return _BY_CODE.get(code, DAMAGED_SOURCE)


def numeric_question(question: str) -> bool:
    return bool(_NUMERIC_QUESTION_RE.search(fold(question)))


def _holds_numbers(table: dict, name: str) -> bool:
    wanted = fold(name)
    for column in table["columns"]:
        path = column.get("header_path") or []
        if wanted in (fold(column["name"]), fold(path[-1]) if path else None):
            values = [cell_text(c) for r in table["rows"] for c in r["cells"] if c["column_id"] == column["id"]]
            values = [v for v in values if v.strip()]
            if values and sum(parse_amount(v) is not None for v in values) * 2 >= len(values):
                return True
    return False


def numeric_request(question: str, plan: Plan | None, table: dict | None) -> bool:
    """Is this a request for a number (see the module docstring)?"""
    if plan is not None:
        if plan.operation in _NUMERIC_OPERATIONS:
            return True
        asked = getattr(plan, "columns", None) or []
        return table is not None and any(_holds_numbers(table, c) for c in asked)
    return numeric_question(question)


def stays_structured(refusal: Refusal, question: str, plan: Plan | None, table: dict | None) -> bool:
    """True when this failed request must end as a limitation instead of falling back to text."""
    return not refusal.is_limitation and numeric_request(question, plan, table)


def record_for(cls: str, reason: str, **extra: object) -> dict:
    return {"class": cls, "reason": reason, **extra}


def render(cls: str, refusal: Refusal, document: str | None) -> str:
    """The deterministic answer text for a failed numeric request."""
    from docket.services.tables.answer import _clean

    where = f" in {_clean(document)}" if document else ""
    detail = _clean(refusal.message)
    lead = _LEAD.get(cls, _LEAD[DAMAGED_SOURCE])
    reason = f"{lead} ({detail})" if detail and detail.lower() not in lead else lead
    return f"The table calculation{where} could not be completed: {reason}. No figure is given."
