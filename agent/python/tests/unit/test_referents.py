"""Referent cardinality on the prose path: synthetic tables only (no real document content)."""

from types import SimpleNamespace

from docket.intelligence import outcome
from docket.intelligence.query import referents
from docket.intelligence.query.service import QueryResult, QueryService

TABLE = """## Sales
Table 1: Sales by region and line (units)
| Region / line | Quarter - Q1 | Quarter - Q2 | Full year |
|---|---|---|---|
| North | | | |
| Widgets | 22.0 | 19.7 | 88.3 |
| Gadgets | 70.8 | 76.9 | 297.3 |
| South | | | |
| Widgets | 10.1 | 11.2 | 40.0 |
| Gadgets | 5.0 | 6.0 | 22.0 |
| Totals | 1 | 2 | 3 |
"""

UNIQUE = """| Line | Q1 | Q2 |
|---|---|---|
| Widgets | 1 | 2 |
| Gadgets | 3 | 4 |
"""


def ev(text):
    return SimpleNamespace(text=text, source_display_name="t.pdf", chunk_id="c1")


def test_a_label_under_several_groups_is_ambiguous_and_lists_each_value():
    found = referents.check("What were Widgets sales in Q2?", "Widgets sales in Q2 were 19.7.", [ev(TABLE)])
    assert found is not None and found["label"] == "Widgets"
    assert [(c["parent"], c["value"]) for c in found["candidates"]] == [("North", "19.7"), ("South", "11.2")]
    text = referents.clarification(found)
    assert "North: 19.7" in text and "South: 11.2" in text and text.rstrip().endswith("Which group do you mean?")


def test_naming_the_group_or_answering_each_reading_or_a_unique_label_is_not_ambiguous():
    assert referents.check("What were Widgets sales in the North in Q2?", "19.7", [ev(TABLE)]) is None
    assert referents.check("What were Widgets in Q2?", "North Widgets 19.7 and South Widgets 11.2", [ev(TABLE)]) is None
    assert referents.check("What were Widgets in Q2?", "2", [ev(UNIQUE)]) is None
    # A label held under one group only, or a question about another label, is unaffected.
    assert referents.check("What were Totals in Q2?", "2", [ev(TABLE)]) is None
    assert referents.check("What was the weather?", "x", [ev(TABLE)]) is None


def test_a_group_heading_is_not_a_row_and_text_without_tables_is_ignored():
    assert referents.check("What was North?", "x", [ev(TABLE)]) is None
    assert referents.check("What were Widgets?", "x", [ev("Widgets were fine in the North and the South.")]) is None


def test_the_hook_turns_an_ambiguous_prose_answer_into_a_clarification_outcome():
    result = QueryResult(question="q", answer="Widgets sales in Q2 were 19.7. [t.pdf #c1]", citations=[], abstained=False, validation_warnings=[], mode="auto")
    update = QueryService._referent_clarification(result, [ev(TABLE)], "What were Widgets sales in Q2?", {})
    assert update is not None and update["ambiguity"]["reason"] == "referent"
    after = result.model_copy(update=update)
    assert outcome.classify(after) == outcome.AnswerOutcome.CLARIFICATION_REQUIRED
    # The typed table engine and abstentions keep their own handling.
    answered = result.model_copy(update={"table_query": {"status": "answered"}})
    assert QueryService._referent_clarification(answered, [ev(TABLE)], "What were Widgets sales in Q2?", {}) is None
    assert QueryService._referent_clarification(result.model_copy(update={"abstained": True}), [ev(TABLE)], "What were Widgets sales in Q2?", {}) is None
    assert outcome.classify(result) == outcome.AnswerOutcome.COMPLETE


# ---- a total asked of several documents ----------------------------------------------------------------------------------

from decimal import Decimal  # noqa: E402

from docket.intelligence.query import multisource  # noqa: E402


def doc(name, text):
    return SimpleNamespace(text=text, source_display_name=name, chunk_id=name)


A = doc("quality.md", "| Line | Defects |\n|---|---|\n| Line 3 | 66 |\n")
B = doc("returns.csv", "line,returns\nLine 3,21\n")
Q = "How many defects and returns were recorded in total for Line 3 in 2024?"


def test_two_operands_without_a_total_are_partial_and_name_the_figures():
    gap = multisource.check(Q, "Defects were 66 in 2024 and returns were 21.", [A, B])
    assert gap is not None and "66" in gap["detail"] and "21" in gap["detail"] and "no total" in gap["detail"]


def test_a_stated_total_or_a_question_that_asks_no_total_is_not_flagged():
    assert multisource.check(Q, "Defects were 66 and returns 21, a total of 87.", [A, B]) is None
    assert multisource.check("How many defects and returns for Line 3?", "66 and 21", [A, B]) is None
    assert multisource.check(Q, "The total is 66.", [A]) is None


def test_a_named_file_with_no_cited_figure_is_named_as_missing():
    q = "What is the total of quality.md and returns.csv and extra.xlsx for Line 3?"
    gap = multisource.check(q, "Defects were 66.", [A])
    assert gap is not None and "extra.xlsx" in gap["detail"] and "returns.csv" in gap["detail"] and "cannot be established" in gap["detail"]
    assert multisource.check("What is the total of quality.md and returns.csv?", "87 (66 + 21)", [A, B]) is None


def test_the_sum_gap_makes_the_answer_partial():
    result = QueryResult(question=Q, answer="Defects 66, returns 21.", citations=[], abstained=False, validation_warnings=[], mode="auto",
                         answer_checks={"violations": [{"code": "sum_incomplete", "detail": "x"}]})
    assert outcome.classify(result) == outcome.AnswerOutcome.PARTIAL
