"""RR-CSV-2: an aggregate over a CSV file is refused when only part of the file is in the evidence."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from docket.services.query.classifier import QueryMode
from docket.services.query.service import CSV_PARTIAL_AGGREGATE_MESSAGE
from docket.services.query.trust import AbstentionReason

from test_multi_source_resolution import fx  # noqa: F401  (fixture)

HEADER = "region,month,units,revenue_usd"
ROWS = [f"{HEADER}\nNorth,{m},{100 + i},{1000 * (i + 1)}" for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"])]
FEW = ROWS[:3]


def _csv(fx, name, vid, sid, rows, kind="csv_row"):  # noqa: F811
    fx.add_doc(name, vid, sid, "/lib", rows)
    with fx.engine.begin() as c:
        c.execute(text("UPDATE evidence_units SET unit_kind=:k WHERE evidence_version_id=:v"), {"k": kind, "v": vid})


@pytest.mark.parametrize("mode", [QueryMode.FAST])
@pytest.mark.parametrize("q", [
    "What is the total revenue for North?",
    "What was the average monthly revenue for North?",
    "Which month had the highest revenue for North?",
    "How many months are listed for North?",
])
def test_partial_csv_aggregate_abstains_without_a_model_call(fx, mode, q):
    _csv(fx, "sales.csv", "ev_csv", "src_csv", ROWS)
    r = fx.svc(top_k=4).ask(q, mode=mode)
    assert r.abstained and r.abstention_reason == AbstentionReason.INSUFFICIENT_SUPPORT.value
    assert r.answer == CSV_PARTIAL_AGGREGATE_MESSAGE and r.citations == []
    assert fx.gw.generate_calls == []


def test_row_lookup_is_not_an_aggregate(fx):
    _csv(fx, "sales.csv", "ev_csv", "src_csv", ROWS)
    r = fx.svc(top_k=4).ask("What were the units for North in March?", mode=QueryMode.FAST)
    assert r.answer != CSV_PARTIAL_AGGREGATE_MESSAGE and fx.gw.generate_calls   # reached the model


def test_aggregate_over_a_csv_whose_every_row_is_in_the_evidence_is_allowed(fx):
    _csv(fx, "small.csv", "ev_small", "src_small", FEW)
    r = fx.svc(top_k=8).ask("What is the total revenue for North?", mode=QueryMode.FAST)
    assert r.answer != CSV_PARTIAL_AGGREGATE_MESSAGE and fx.gw.generate_calls


def test_legacy_cell_level_csv_is_always_partial(fx):
    _csv(fx, "sales.csv", "ev_csv", "src_csv", ["North", "January", "100", "1000"], kind="csv_cell")
    # only some cells retrieved for a 4-cell file is impossible here (top_k 8 holds all); shrink to force a sample
    r = fx.svc(top_k=2).ask("What is the total revenue for North?", mode=QueryMode.FAST)
    assert r.abstained and r.answer == CSV_PARTIAL_AGGREGATE_MESSAGE


def test_non_csv_documents_are_never_guarded(fx):
    fx.add_doc("memo.txt", "ev_memo", "src_memo", "/lib", [f"Revenue item {i} totals {i}00." for i in range(12)])
    r = fx.svc(top_k=4).ask("What is the total revenue across all items?", mode=QueryMode.FAST)
    assert r.answer != CSV_PARTIAL_AGGREGATE_MESSAGE and fx.gw.generate_calls


def test_agent_path_is_guarded_too(fx):
    from test_answer_completeness import ReadingAgent

    _csv(fx, "sales.csv", "ev_csv", "src_csv", ROWS)
    agent = ReadingAgent(["ev_csv_0", "ev_csv_1"], answer="The total is 3000 [x].")
    r = fx.svc(agent=agent, top_k=4).ask("What is the total revenue for North?", mode=QueryMode.AGENT)
    assert r.abstained and r.answer == CSV_PARTIAL_AGGREGATE_MESSAGE and r.citations == []
    assert r.abstention_reason == AbstentionReason.INSUFFICIENT_SUPPORT.value
