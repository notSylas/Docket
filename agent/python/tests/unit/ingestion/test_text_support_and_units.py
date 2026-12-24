"""Prose a mixed question needs is acquired from retrieved passages (not supplied); unknown units never combine across tables."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from docket.intelligence.tables.combine import align
from docket.intelligence.tables.compose import propose
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.query import TableOutcome


def _evidence(text, name="irs.pdf"):
    return SimpleNamespace(text=text, source_display_name=f"/lib/{name}", chunk_id="c1")


def _outcome(answer):
    return TableOutcome("answered", {}, answer, [], document="irs.pdf")


Q = "How much higher is the phaseout amount for joint filers, and what investment income level makes the credit unavailable?"
TABLE_ANSWER = "Phaseout amount for joint filers: 64,430; for other filers: 57,310. Difference 7,120."
PROSE = "The credit is not allowed under section 32(i) if the aggregate amount of certain investment income exceeds $11,950. Other text follows here."


def test_the_sentence_that_answers_the_unanswered_clause_is_proposed():
    got = propose(Q, _outcome(TABLE_ANSWER), [_evidence(PROSE)], {"irs.pdf"})
    assert [c.kind for c in got] == ["quote"] and got[0].document == "irs.pdf" and got[0].texts[0].startswith("The credit is not allowed")


def test_a_single_question_gets_no_prose_and_neither_does_a_document_outside_the_answer():
    single = "What investment income level makes the credit unavailable?"
    assert propose(single, _outcome(TABLE_ANSWER), [_evidence(PROSE)], {"irs.pdf"}) == []
    assert propose(Q, _outcome(TABLE_ANSWER), [_evidence(PROSE, "other.pdf")], {"irs.pdf"}) == []


def test_a_table_row_chunk_is_not_prose():
    rows = "| Item | Value |\n| investment income credit | 11,950 |\n| investment income level | 1 |"
    assert propose(Q, _outcome(TABLE_ANSWER), [_evidence(rows)], {"irs.pdf"}) == []


def test_two_amounts_stated_for_the_same_act_are_summed_by_code():
    q = "How much did the Foundation transfer to the Endowment, and are donor gifts recognized as revenue?"
    text = "The Foundation transferred $10,706,812 donor-designated gifts and $624,137 Foundation gifts to the Endowment during the year."
    got = propose(q, _outcome("Payable to the Endowment: 525,607."), [_evidence(text)], {"irs.pdf"})
    assert got and got[0].kind == "figure_sum" and got[0].texts == ["$10,706,812", "$624,137"]


def test_two_figures_that_state_no_unit_are_not_shown_to_share_one_across_tables():
    with pytest.raises(Refusal):
        align("ratio", None, None)
    with pytest.raises(Refusal):
        align("difference", "no stated unit", "no stated unit")
    assert align("difference", None, None, same_table=True)[2] is None  # figures of one table share its unit
    assert align("ratio", "USD thousands", "USD thousands")[2] is None  # stated and equal
