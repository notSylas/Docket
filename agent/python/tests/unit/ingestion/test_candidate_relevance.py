"""A document of many tables is offered by how well each table's own words match the question, not only by retrieved passages."""

from __future__ import annotations

from docket.intelligence.tables.query import TableQuery
from docket.intelligence.tables.relevance import phrase_bonus, question_phrases, rank_scores, table_terms, table_texts


def _table(tid, columns, labels, passages):
    cols = [{"id": f"{tid}c{i}", "name": n} for i, n in enumerate(columns)]
    rows = [{"id": f"{tid}r{i}", "passages": [p] if p else [], "locator": {"row": i},
             "cells": [{"column_id": cols[0]["id"], "text": label, "value": label, "value_type": "text"}]}
            for i, (label, p) in enumerate(zip(labels, passages))]
    return {"id": tid, "columns": cols, "rows": rows}


def _record(name, tables):
    return {"identity": {"file_name": name}, "tables": tables}


def _query(recovery):
    return TableQuery(object(), object(), max_tables=3, recovery=recovery)


def test_the_table_that_prints_the_question_words_outranks_one_that_merely_holds_a_retrieved_passage():
    wanted = _table("t_wanted", ["Classification", "Outlays"], ["Department of Education", "Department of Labor"], [None, None])
    other = _table("t_other", ["Item", "Receipts"], ["Customs duties", "Excise taxes"], ["p1", "p2"])
    filler = _table("t_filler", ["Item", "Debt"], ["Bonds", "Notes"], [None, None])
    records = {"v1": _record("mts.pdf", [other, wanted, filler])}
    question = "What were the Department of Education outlays?"
    # without recovery only the table with a retrieved passage is a candidate
    assert [t["id"] for _v, _r, t in _query(False).candidates(records, ["p1"], [], question, ["v1"])] == ["t_other"]
    # with recovery every table of the reached document is a candidate and the matching one leads
    offered = [t["id"] for _v, _r, t in _query(True).candidates(records, ["p1"], [], question, ["v1"])]
    assert offered[0] == "t_wanted" and set(offered) == {"t_wanted", "t_other", "t_filler"}


def test_a_word_every_table_has_counts_for_nothing_and_a_longer_run_of_the_question_scores_more():
    a = {"deficit", "fiscal"}
    b = {"deficit", "fiscal", "outlay"}
    scores = rank_scores("deficit outlays fiscal", [a, b])
    assert scores[1] > scores[0]
    same = rank_scores("deficit", [{"deficit", "x"}, {"deficit", "y"}])
    assert same[0] == same[1]
    assert "department of education" in question_phrases("the Department of Education's outlays")
    table = _table("t", ["Classification"], ["Department of Education"], [None])
    assert phrase_bonus("outlays of the Department of Education", table_texts(table)) > phrase_bonus("outlays of the Department", table_texts(table))
    assert table_terms(table) >= {"department", "education", "classification"}
