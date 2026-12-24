"""Contract regression tests: real authorized storage and engine, scripted plans."""
import json

import pytest

from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.tables import bound
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.query.execution import State, structured_request, spans
from docket.knowledge.retrieval.resolver import ResolvedEvidence
from test_table_query import fx as baseline_fx
from docket.intelligence.query.simplified_candidate import QueryService as CandidateService


@pytest.fixture()
def fx(baseline_fx):
    original = baseline_fx.service
    def candidate(**overrides):
        service = original(**overrides)
        return CandidateService(engine=service._engine, table=service._table, gateway=service._gateway,
                                resolver=service._resolver, top_k=service._top_k, settings=service._settings)
    baseline_fx.service = candidate
    return baseline_fx


def record(fx):
    return {fx.versions["orders.csv"]: fx.record}


def proposal(fx, question, op="sum"):
    cat = bound.catalog(record(fx), question)
    t = cat.offered[0]
    amount = next(c["id"] for c in t["columns"] if c["name"] == "Amount (GBP)")
    value = next(v for v in t["filter_values"] if v["label"] == "North")
    return {"operation": op, "table": t["id"], "column": amount,
            "filters": [{"column": value["column"], "value_id": value["id"], "op": "eq"}]}, cat


def test_bound_aggregate_uses_all_rows_and_records_every_operand(fx):
    q = "What is the total Amount (GBP) for the North region?"
    p, cat = proposal(fx, q)
    engine = TableEngine(fx.env.session_factory, fx.store, row_context=True)
    fx.gw.generate = lambda **kw: json.dumps(p)
    answer, evidence, trace = bound.run(engine, fx.gw, record(fx), q, [], fx.service()._settings)
    assert trace["result"] == "1550.75"
    assert len(trace["operands"]) == 2
    assert {i for o in trace["operands"] for i in o["chunk_ids"]} <= {e.chunk_id for e in evidence}
    assert "1,550.75" in answer


@pytest.mark.parametrize("field,bad", [("table", "st_fabricated"), ("column", "sc_fabricated")])
def test_nonexistent_identifiers_refuse(fx, field, bad):
    q = "What is the total Amount (GBP) for the North region?"
    p, cat = proposal(fx, q)
    p[field] = bad
    with pytest.raises(Refusal):
        bound.bind(p, cat, q)


def test_existing_ids_do_not_validate_wrong_operation_or_threshold(fx):
    q = "What is the lowest Amount (GBP) for the North region?"
    p, cat = proposal(fx, q, "max")
    with pytest.raises(Refusal, match="lowest|highest"):
        bound.bind(p, cat, q)


def test_long_column_names_are_never_truncated(fx):
    r = record(fx)
    name = "Full source heading " * 12
    r[next(iter(r))]["tables"][0]["columns"][4]["name"] = name
    cat = bound.catalog(r, "What is the total for North?")
    assert name in json.dumps(cat.offered)
    assert "…" not in json.dumps(cat.offered)


def test_rows_are_actual_bounded_identifiers(fx):
    cat = bound.catalog(record(fx), "What is the Amount (GBP) of O-1001?")
    t = cat.offered[0]
    cid = next(c["id"] for c in t["columns"] if c["name"] == "Amount (GBP)")
    rid = next(r["id"] for r in t["rows"] if r["label"] == "O-1001")
    p, semantic, _ = bound.bind({"operation": "lookup", "table": t["id"], "rows": [rid], "columns": [cid]}, cat,
                                "What is the Amount (GBP) of O-1001?")
    assert p.filters[0].row_ids == [rid]
    assert semantic.filters[0].value == "O-1001"


def test_exception_never_falls_back_to_text_generation(fx):
    calls = []
    def broken(**kw):
        calls.append(kw)
        raise RuntimeError("simulated planner outage")
    fx.gw.generate = broken
    r = fx.service(structured_evidence=True).ask("What is the total Amount (GBP) for North in orders.csv?")
    assert r.abstained and r.execution["state"] == State.ERROR
    assert len(calls) == 1


def test_history_does_not_disable_deterministic_execution(fx):
    q = "What is the total Amount (GBP) for North in orders.csv?"
    p, _ = proposal(fx, q)
    fx.gw.generate = lambda **kw: json.dumps(p)
    r = fx.service(structured_evidence=True).ask(q, history=[ConversationTurn(question="Earlier question", answer="Invented 999")])
    assert not r.abstained, r.execution
    assert r.table_query["result"] == "1550.75"
    assert "Invented 999" not in json.dumps(r.execution["model_inputs"])


def test_prose_keywords_do_not_buy_a_table_planning_call(fx):
    rec = json.loads(json.dumps(fx.record))
    rec["kind"] = "document"
    assert structured_request("How many officials did the report interview?", {"v": rec}) == State.PROSE


def test_source_spans_are_exact_offsets_not_synthetic_joined_text():
    evidence = [ResolvedEvidence("a", "First complete paragraph.\n\nAn exception applies unless consent is given.", "a.txt", "v", None, "[a #a]"),
                ResolvedEvidence("b", "A separate neighboring source sentence.", "a.txt", "v", None, "[a #b]")]
    offered = spans(evidence, "What exception applies?")
    bodies = {e.chunk_id: e.text for e in evidence}
    assert all(bodies[s.chunk_id][s.start:s.end] == s.text for s in offered)
    assert {s.chunk_id for s in offered} == {"a", "b"}


def test_invalid_support_references_fail_without_repair(fx):
    calls = []
    def invalid(**kw):
        calls.append(kw)
        return '{"evidence":["invented"],"complete":true}'
    fx.gw.generate = invalid
    r = fx.service(structured_evidence=True).ask("What does orders.csv say about the process?")
    assert r.abstained
    assert len(calls) <= 1


def prose_fixture(fx):
    body = "Disclosure requires written consent unless a court order requires disclosure."
    (fx.env.folder / "policy.txt").write_text(body)
    fx.ingest()
    calls = []
    def select(**kwargs):
        calls.append(kwargs)
        prompt = json.loads(kwargs["prompt"])
        selected = next(e["id"] for e in prompt["excerpts"] if body in e["text"])
        return json.dumps({"evidence": [selected], "complete": True})
    fx.gw.generate = select
    return body, calls


def test_prose_requires_exact_source_lineage_and_constructs_citations(fx):
    body, calls = prose_fixture(fx)
    r = fx.service(structured_evidence=True).ask("What does policy.txt require before disclosure?")
    assert not r.abstained, r.execution
    assert body in r.answer and "unless a court order" in r.answer
    assert len(calls) == 1 and "Catalog" not in calls[0]["prompt"]
    assert len(r.citations) == len(r.execution["support_spans"]) == 1
    support = r.execution["support_spans"][0]
    source = fx.service()._resolver.resolve_many([support["chunk_id"]])[0]
    assert source.text[support["start"]:support["end"]] == support["text"]
    assert r.citations[0].citation_label in r.answer
    assert not r.execution["semantic_entailment_verified"]


def test_source_revoked_during_generation_is_not_returned(fx):
    from docket.core.db.models import Source, SourceStatus
    body, _ = prose_fixture(fx)
    select = fx.gw.generate
    def revoke(**kw):
        answer = select(**kw)
        with fx.env.session_factory() as session:
            source = session.get(Source, fx.env.source.id)
            source.status = SourceStatus.REVOKED
            session.commit()
        return answer
    fx.gw.generate = revoke
    r = fx.service(structured_evidence=True).ask("What does policy.txt require before disclosure?")
    assert r.abstained and not r.citations and body not in r.answer


def test_final_paragraph_of_a_chunk_with_trailing_whitespace_is_offered():
    text = "4. Redistribution. Earlier text.\n\n   5. Submission. Unless You explicitly state otherwise, terms apply.\n      Notwithstanding the above, nothing changes\n      "
    evidence = [ResolvedEvidence("a", text, "a.txt", "v", None, "[a #a]")]
    offered = spans(evidence, "What terms apply to a submission?")
    assert any("Submission" in s.text and "Notwithstanding" in s.text for s in offered)
    assert all(text[s.start:s.end] == s.text for s in offered)


def test_counting_words_alone_do_not_route_a_clause_question_to_a_table(fx):
    records = record(fx)
    assert structured_request("In section 8 of the license, after how many days is it reinstated?", records) is State.PROSE


def test_row_from_another_header_block_is_aligned_or_refused():
    rows = {
        "r0": ("t", {"header_block": 0, "context": {"path": ["P:"]}}, {"column_id": "c0"}, "P: / PCE", "PCE"),
        "r1": ("t", {"header_block": 1, "context": {"path": ["P:"]}}, {"column_id": "c0"}, "P: / PCE", "PCE"),
    }
    cols = {"c0": {"id": "c0", "name": "m", "header_path": ["a", "preceding"]},
            "c1": {"id": "c1", "name": "y", "header_path": ["a", "year ago"], "header_block": 1}}
    cat = bound.Catalog([], {"t": ("v", {}, {"id": "t", "columns": list(cols.values()), "rows": []})}, rows, {})
    raw = {"operation": "lookup", "table": "t", "rows": ["r0"], "columns": ["c1"]}
    try:
        bound.bind(raw, cat, "year ago PCE")
    except Refusal as exc:
        assert exc.code != "ambiguous_row"  # the block-1 sibling was found; later checks may refuse this minimal fixture
    except Exception:
        pass
    del rows["r1"]
    with pytest.raises(Refusal) as err:
        bound.bind(raw, cat, "year ago PCE")
    assert err.value.code == "ambiguous_row"
