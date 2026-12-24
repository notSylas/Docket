"""Deterministic observations, and the fallback to prose when a table was offered for a question that was not about it."""
from types import SimpleNamespace

from docket.intelligence.analysis.observe import Analyst, stems
from docket.intelligence.query.service import QueryService


def _table(columns, rows):
    cols = [{"id": f"c{i}", "name": n} for i, n in enumerate(columns)]
    return {"columns": cols, "header_passages": ["head"],
            "rows": [{"passages": [f"r{i}"], "cells": [{"column_id": f"c{j}", "value": v} for j, v in enumerate(r)]}
                     for i, r in enumerate(rows)]}


def _observe(columns, rows):
    entry = {"items": [], "possible": []}
    Analyst.__new__(Analyst)._observe(_table(columns, rows), entry)
    return entry


def test_changes_are_computed_and_cited_and_a_difference_is_not_called_profit():
    entry = _observe(["Quarter", "Sales (GBP)", "Expenses (GBP)"],
                     [["Q1", "200", "150"], ["Q2", "260", "180"], ["Q3", "250", ""]])
    texts = " ".join(i["text"] for i in entry["items"])
    assert "Sales (GBP) rose from 200 in Q1 to 250 in Q3 (+50, 25%)" in texts
    assert "from 260 in Q2" not in texts and "-10, -3.85% from Q2 to Q3" in texts
    assert "Expenses (GBP) has no usable value for Q3." in texts
    assert "the file does not say it is profit" in texts
    assert all(i["chunk_ids"] for i in entry["items"])


def test_names_are_not_periods_and_conflicting_rows_are_reported():
    entry = _observe(["Item", "Price"], [["Tea", "3"], ["Coffee", "4"], ["Tea", "5"]])
    kinds = [i["kind"] for i in entry["items"]]
    assert "trend" not in kinds and "latest_change" not in kinds
    assert any(i["kind"] == "conflict" and "Tea appears twice" in i["text"] for i in entry["items"])


def _passage(name, version, text):
    return SimpleNamespace(source_display_name=name, evidence_version_id=version, text=text, chunk_id=version)


def _prose(question, record, passages):
    service = QueryService.__new__(QueryService)
    service._resolver = SimpleNamespace(resolve_many=lambda ids: passages)
    ranked = [SimpleNamespace(chunk_id=p.chunk_id) for p in passages]
    return service._prose_instead(question, record, ranked, [p.evidence_version_id for p in passages])


QUESTION = "How many days of annual leave do staff get?"
NOT_ABOUT = {"contract": {"class": "unresolved_intent", "engaged": False}}


def test_a_policy_question_is_answered_from_prose_when_the_offered_table_is_unrelated():
    passages = [_passage("Menu.csv", "v_menu", "annual leave days staff"),
                _passage("Staff-Handbook.pdf", "v_book", "Every employee receives 18 days of paid annual leave.")]
    assert _prose(QUESTION, NOT_ABOUT, passages) == ["v_book"]


def test_the_limitation_stands_when_the_table_is_engaged_or_no_prose_covers_the_question():
    covering = [_passage("Staff-Handbook.pdf", "v_book", "18 days of annual leave for staff")]
    assert _prose(QUESTION, {"contract": {"class": "unresolved_intent", "engaged": True}}, covering) is None
    assert _prose(QUESTION, {"contract": {"class": "ambiguous_data"}}, covering) is None
    assert _prose(QUESTION, NOT_ABOUT, [_passage("Menu.csv", "v_menu", "annual leave days staff")]) is None
    assert _prose(QUESTION, NOT_ABOUT, [_passage("Notes.md", "v_n", "The boiler is checked daily.")]) is None


def test_stems_ignore_function_words():
    assert stems("How many days of leave do the staff take?") == {"days", "leave", "staff"}
