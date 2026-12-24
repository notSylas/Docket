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

Wrong routing is not a failed calculation (`misrouted`). A table was offered only because a retrieved passage sat
in it. When the question is about a document's prose and every offered table is a table found inside a PDF, and the
question engages none of them (it names no word of any column heading, no table number, no row label or cell text),
then no calculation over table cells was asked for, and a refusal that arose from the proposal stage (no supported
operation, plan mismatch, unknown column or table, invalid plan) means "this is not a table question". The request
returns to ordinary retrieval and generation, flagged ``prose_fact`` with ``misrouted``. Everything else stays final:
a spreadsheet or CSV in the offered tables (its cells are the data), a question that engages an offered table,
and every limitation (damaged, ambiguous, incomplete or unverified data) and no-matching-row result.
"""

from __future__ import annotations

import re

from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Plan
from docket.intelligence.tables.units import cell_text, fold, parse_amount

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
_NUMERIC_OPERATIONS = frozenset({"count", "sum", "average", "min", "max", "row_sum", "row_average", "row_min", "row_max", "difference", "compare"})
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


_WORD_RE = re.compile(r"[a-z][a-z0-9'-]*")
_TABLE_REF_RE = re.compile(r"\b(?:table|tables|figure|exhibit|appendix)\s+[a-z]?\d")
# Words that say how a figure is wanted, or that join a sentence together; they never identify a table.
_NOT_ABOUT_A_TABLE = frozenset(
    "the and for are was were has have had did does not with from that this than then into over under also only both "
    "other same what which when where who whom whose why how many much number numbers count counts total totals "
    "percent percentage average mean amount amounts value values all any each its their there these those about "
    "between among such more most less least can could would should will may might shall one two three four five six "
    "seven eight nine ten per set had ago".split()
)
_MAX_NAME_WORDS = 8
_SENTENCE_OVERLAP = 3
# A refusal at the proposal stage; it says nothing about the data.
_ROUTING_CODES = frozenset({"unsupported", "plan_mismatch", "unknown_column", "unknown_table", "invalid_plan"})


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(fold(text)) if len(w) >= 3 and w not in _NOT_ABOUT_A_TABLE}


def _identity_words(record: dict | None) -> set[str]:
    """The words of the document's own file name ("hx400_pump_maintenance_manual", "harlow_airport_operations_report_2024"), also with
    punctuation removed ("hx400"): what names the DOCUMENT, which every one of its tables shares."""
    if not record:
        return set()
    stem = str(record["identity"]["file_name"]).rsplit(".", 1)[0].casefold()
    words = {w for w in re.split(r"[^a-z0-9]+", stem) if len(w) >= 3}
    return words | {re.sub(r"[^a-z0-9]", "", w) for w in words}


def engages(question: str, table: dict, record: dict | None = None) -> bool:
    """Does the question refer to this table: a heading word, a table number, a row label or a cell text? With `record`, a word that
    only names the DOCUMENT (the model code or the organisation in its file name, repeated in a heading) does not count: a question
    about "the HX-400 pump's runways" shares "HX-400" with a column heading and still asks about nothing the table holds."""
    asked = fold(question)
    if _TABLE_REF_RE.search(asked):
        return True
    asked_words = _content_words(question)
    if record is not None:
        named = _identity_words(record)
        asked_words = {w for w in asked_words if w not in named and re.sub(r"[^a-z0-9]", "", w) not in named}
    for column in table["columns"]:
        heading = " ".join([column["name"], *(column.get("header_path") or [])])
        # A heading that is a whole sentence is text the parser took for a header, not a column name: it engages only
        # when the question shares several of its words.
        needed = 1 if len(set(_WORD_RE.findall(fold(column["name"])))) <= _MAX_NAME_WORDS else _SENTENCE_OVERLAP
        if len(asked_words & _content_words(heading)) >= needed:
            return True
    padded = f" {' '.join(_WORD_RE.findall(asked))} "
    for row in table["rows"]:
        for cell in row["cells"]:
            text = " ".join(_WORD_RE.findall(fold(cell_text(cell))))
            if len(text) >= 4 and parse_amount(text) is None and f" {text} " in padded:
                return True
    return False


def misrouted(refusal: Refusal, question: str, offered: list[tuple[str, dict, dict]], *, identity_aware: bool = False) -> bool:
    """True when this refusal means the question was never a calculation over table cells (see the docstring). `identity_aware`: a
    word of the document's own file name does not engage a table (see `engages`)."""
    return (
        refusal.code in _ROUTING_CODES and bool(offered)
        and all(record["kind"] == "document" for _, record, _ in offered)
        and not any(engages(question, table, record if identity_aware else None) for _, record, table in offered)
    )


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
    from docket.intelligence.tables.answer import _clean

    where = f" in {_clean(document)}" if document else ""
    detail = _clean(refusal.message)
    lead = _LEAD.get(cls, _LEAD[DAMAGED_SOURCE])
    reason = f"{lead} ({detail})" if detail and detail.lower() not in lead else lead
    return f"The table calculation{where} could not be completed: {reason}. No figure is given."
