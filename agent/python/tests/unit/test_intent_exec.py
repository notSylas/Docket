"""Intent-layer prototype (`intelligence/query/intent_exec.py`): catalog and authorization, intent repair, table vs text,
evidence requirements, selection, thinking, call counting. Real synthetic library, scripted gateway, no model."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from _doc_identity_library import build_library

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.prompts.shared import ABSTENTION_PHRASE
from docket.intelligence.query import intent_exec as ix
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.scope import QueryScope, resolve as resolve_scope
from docket.intelligence.query.service import QueryService
from docket.knowledge.sources.documents import document_id_for
from docket.intelligence.tables.query import TableOutcome
from sqlalchemy import text


class Scripted(FakeInferenceGateway):
    """Answers by call kind: the intent call gets `intent`, anything else `answer`."""

    def __init__(self):
        super().__init__()
        self.intent = "{}"
        self.answer = "Governing law is Ohio."

    def generate(self, *, system, prompt, **opts):
        self.generate_calls.append({"system": system, "prompt": prompt, **opts})
        if system == ix.INTENT_SYSTEM:
            return self.intent
        tag = re.search(r"\[[^\]\n]{1,200}\]", prompt.split("Context:", 1)[-1])
        return f"{self.answer} {tag.group(0) if tag else ''}"


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path):
    gw = Scripted()
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    sf = get_session_factory(migrated_sqlite_engine)
    svc = QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                       top_k=8, settings=Settings())
    ex = ix.IntentExecutor(svc, ix.CallBudget(20))
    hybrid_calls = []
    real = svc._hybrid

    def spy(question, standalone, scope_ids, top_k=None):
        hybrid_calls.append({"q": question, "scope": None if scope_ids is None else list(scope_ids), "top_k": top_k})
        return real(question, standalone, scope_ids, top_k)

    svc._hybrid = spy
    return SimpleNamespace(gw=gw, svc=svc, ex=ex, engine=migrated_sqlite_engine, sf=sf, hybrid=hybrid_calls)


def label(fx, fragment):
    return next(e.label for e in fx.ex.catalog(None) if fragment in e.file)


def intent_json(**kw):
    return json.dumps({"documents": [], "mode": "text", "needs": [], "simple": False, "question": "", **kw})


def chunk(cid, text_, doc="d1"):
    return SimpleNamespace(chunk_id=cid, text=text_, evidence_version_id=doc)


# -- repair ----------------------------------------------------------------------------------------------------------


def catalog_of(*labels):
    return [ix.Entry(label, f"v{label}", f"{label}.pdf", "", False) for label in labels]


def test_garbage_intent_falls_back_to_text_and_the_whole_catalog():
    for raw in ("", "no json here", "{broken", "[1,2]", None):
        intent = ix.repair_intent(raw, catalog_of("D1"), "q?")
        assert intent.mode == "text" and intent.documents == [] and intent.needs == [] and not intent.simple
        assert intent.question == "q?" and "unparseable" in intent.repairs


def test_unknown_ids_are_dropped_and_forms_are_normalised():
    raw = json.dumps({"documents": ["d1", "3", "D9", "x", "D1"], "mode": "TABLE", "needs": "revenue", "simple": "true"})
    intent = ix.repair_intent(raw, catalog_of("D1", "D3"), "q")
    assert intent.documents == ["D1", "D3"] and intent.mode == "table" and intent.needs == ["revenue"] and intent.simple
    assert any(r.startswith("unknown_document") for r in intent.repairs)


def test_missing_fields_get_defaults_and_needs_are_capped():
    intent = ix.repair_intent(json.dumps({"needs": [f"n{i}" for i in range(9)] + ["", None]}), catalog_of("D1"), "q")
    assert intent.mode == "text" and len(intent.needs) == ix.MAX_NEEDS and "missing:documents" in intent.repairs
    assert ix.repair_intent('{"mode": "spreadsheet"}', catalog_of("D1"), "q").mode == "text"
    assert ix.repair_intent(intent_json(question=" Who  chairs it? "), catalog_of("D1"), "q").question == "Who chairs it?"


# -- coverage and selection --------------------------------------------------------------------------------------------


def test_coverage_needs_all_tokens_in_one_chunk_numbers_exact():
    chunks = [chunk("a", "The target range was raised to 4.5 to 4.75 percent."), chunk("b", "Reserve balances paid 4.65 percent.")]
    found = ix.coverage(["target range 4.75 percent", "range 4.50", "reserve balance rate", "Target Ranges"], chunks)
    assert found["target range 4.75 percent"] == ["a"]
    assert found["range 4.50"] == []  # 4.50 is not 4.5: numbers are exact
    assert found["reserve balance rate"] == []  # "rate" is nowhere
    assert found["Target Ranges"] == ["a"]  # case and plural tolerant


def test_a_short_need_may_be_covered_across_chunks_but_a_long_one_may_not():
    chunks = [chunk("a", "alpha is here"), chunk("b", "beta is here")]
    assert ix.coverage(["alpha beta"], chunks)["alpha beta"] == ["a", "b"]
    assert ix.coverage(["alpha beta gamma delta"], chunks + [chunk("c", "gamma delta")])["alpha beta gamma delta"] == []


def test_covering_chunks_come_first_and_the_cap_holds():
    chunks = [chunk(f"c{i}", f"filler {i}") for i in range(12)] + [chunk("hit", "needle value 42")]
    covers = ix.coverage(["needle 42"], chunks)
    picked, protected = ix.select_evidence(chunks, covers, {"d1"})
    assert [c.chunk_id for c in picked][0] == "hit" and len(picked) == ix.EVIDENCE_CAP and "hit" in protected
    assert [c.chunk_id for c in picked][1:4] == ["c0", "c1", "c2"]


def test_every_chosen_document_keeps_at_least_one_chunk_even_beyond_the_cap():
    chunks = [chunk(f"a{i}", f"x{i}", "d1") for i in range(10)] + [chunk("b0", "y", "d2"), chunk("c0", "z", "d3")]
    picked, protected = ix.select_evidence(chunks, {}, {"d1", "d2", "d3"})
    assert {"b0", "c0"} <= {c.chunk_id for c in picked} and len(picked) == ix.EVIDENCE_CAP
    assert {"b0", "c0"} <= protected


# -- budget and counting -----------------------------------------------------------------------------------------------


def test_budget_raises_before_the_call_that_would_exceed_it():
    budget = ix.CallBudget(2)
    inner = FakeInferenceGateway(canned_response="x")
    gw = ix.CountingGateway(inner, budget)
    gw.generate(system="s", prompt="p")
    gw.generate(system="s", prompt="p")
    with pytest.raises(ix.BudgetExceeded):
        gw.generate(system="s", prompt="p")
    assert len(inner.generate_calls) == 2 and budget.used == 2
    assert gw.embed("x")  # embeddings are neither counted nor limited


def test_a_budget_stops_the_question_before_the_answer_call(fx):
    fx.gw.intent = intent_json()
    fx.ex._gw.budget = ix.CallBudget(1)
    with pytest.raises(ix.BudgetExceeded):
        fx.ex.ask("Which law governs?")
    assert len(fx.gw.generate_calls) == 1  # only the intent call reached the model


# -- paths ---------------------------------------------------------------------------------------------------------------


def test_a_text_question_makes_one_intent_call_and_one_answer_call(fx):
    fx.gw.intent = intent_json(question="Which law governs zqashworth?", needs=["governing law"], simple=True)
    result = fx.ex.ask("Which law governs zqashworth?")
    assert result.route == "intent_text" and result.calls == {"total": 2, "by_kind": {"intent": 1, "answer": 1}}
    assert fx.gw.generate_calls[0]["format"] == "json" and fx.gw.generate_calls[0]["think"] is False
    assert fx.gw.generate_calls[0]["options"]["temperature"] == 0.0


def test_a_prose_question_with_numbers_never_enters_the_table_path(fx, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("table path entered")

    monkeypatch.setattr(ix, "TableQuery", forbidden)
    fx.gw.intent = intent_json(mode="text", needs=["indicators with no target", "25 indicators"], question="how many?")
    result = fx.ex.ask("How many of the 25 indicators had no target set in all?")
    assert result.route == "intent_text" and "structured_failed" not in result.record


def fake_query(fx, monkeypatch, outcome_for):
    seen = {}

    class Fake:
        def __init__(self, engine, gateway, **kw):
            self.gateway = gateway
            seen["kw"] = kw

        def run(self, question, allowed, retrieved, named=(), hints=()):
            seen["allowed"] = list(allowed)
            self.gateway.generate(system="plan", prompt=question, options={}, think=False, format="json")
            return outcome_for()

    monkeypatch.setattr(ix, "TableQuery", Fake)
    monkeypatch.setattr(ix, "load_structure", lambda store, vid, schema: {"tables": [{}]})
    return seen


def test_table_mode_answers_deterministically_with_two_calls_and_no_answer_call(fx, monkeypatch):
    ev = fx.svc._resolver.resolve("ev_p_0")
    seen = fake_query(fx, monkeypatch, lambda: TableOutcome("answered", {"status": "answered"}, f"Total is 42 {ev.citation_label}", [ev]))
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], mode="table")
    result = fx.ex.ask("What is the total?")
    assert result.route == "intent_table" and result.answer.startswith("Total is 42")
    assert result.calls["by_kind"] == {"intent": 1, "planner": 1} and result.citations[0].chunk_id == "ev_p_0"
    assert seen["allowed"] == ["ev_p"]  # the chosen document only
    assert seen["kw"]["numeric_contract"] is False


@pytest.mark.parametrize("code", ["plan_mismatch", "unsupported", "unknown_column"])
def test_a_failed_plan_continues_on_the_text_path_with_a_note(fx, monkeypatch, code):
    fake_query(fx, monkeypatch, lambda: TableOutcome("fallback", {"status": "fallback", "refusal": {"code": code}}))
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], mode="table", needs=["governing law"])
    result = fx.ex.ask("Which law governs zqashworth?")
    assert result.route == "intent_text" and result.record["structured_failed"] == code
    assert result.calls["by_kind"] == {"intent": 1, "planner": 1, "answer": 1}


def test_a_data_limitation_stays_terminal(fx, monkeypatch):
    fake_query(fx, monkeypatch, lambda: TableOutcome("limitation", {"status": "limitation"}, "The table is ambiguous."))
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], mode="table")
    result = fx.ex.ask("What is the total?")
    assert result.route == "intent_limitation" and result.abstained and result.answer == "The table is ambiguous."
    assert "answer" not in result.calls["by_kind"]


def test_table_mode_over_documents_without_tables_uses_the_text_path(fx):
    fx.gw.intent = intent_json(mode="table", needs=["governing law"])
    result = fx.ex.ask("Which law governs zqashworth?")
    assert result.route == "intent_text" and result.record["structured_failed"] == "no_tables_in_chosen_documents"
    assert "planner" not in result.calls["by_kind"]


# -- evidence requirements -------------------------------------------------------------------------------------------------


def test_a_covered_need_triggers_no_recovery_and_an_uncovered_one_exactly_one(fx):
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], needs=["governing law Ohio", "warranty period"], simple=True)
    result = fx.ex.ask("Which law governs zqashworth?")
    need = result.record["needs"]
    assert need["before"] == {"governing law Ohio": True, "warranty period": False} and need["recovered"] == ["warranty period"]
    assert need["after"]["warranty period"] is False
    recoveries = [h for h in fx.hybrid if h["top_k"] == 2]
    assert len(recoveries) == 1 and recoveries[0]["q"].startswith("warranty period")
    assert "Evidence for: warranty period was not found in the retrieved passages" in fx.gw.generate_calls[-1]["prompt"]


def test_recovery_is_bounded_to_two_per_question(fx):
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], needs=["alpha1", "beta2", "gamma3", "delta4"], simple=False)
    result = fx.ex.ask("Which law governs zqashworth?")
    assert len([h for h in fx.hybrid if h["top_k"] == 2]) == ix.MAX_RECOVERIES == len(result.record["needs"]["recovered"])
    assert "was not found" not in fx.gw.generate_calls[-1]["prompt"]  # the note is only for specific-fact questions


@pytest.mark.parametrize("simple", [True, False])
def test_thinking_is_off_exactly_when_the_question_is_simple(fx, simple):
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], simple=simple)
    result = fx.ex.ask("Which law governs zqashworth?")
    assert fx.gw.generate_calls[-1]["think"] is (not simple) and result.record["think"] is (not simple)
    assert ix.adaptive.THINK_OVERRIDE.get() is None  # never leaks past the question
    assert ix.ADAPTIVE_QUOTE_NOTE in fx.gw.generate_calls[-1]["system"]


# -- authorization ------------------------------------------------------------------------------------------------------------


def test_out_of_scope_documents_are_never_listed_named_or_fetched(fx):
    with fx.engine.connect() as c:
        source, path = c.execute(text("SELECT source_id, file_path FROM evidence_versions WHERE id='ev_p'")).one()
    scope = QueryScope.for_documents([document_id_for(source, path)])
    listed = [e.file for e in fx.ex.catalog(resolve_scope(fx.engine, scope))]
    assert len(listed) == 1 and "ASHWORTH" in listed[0] and len(fx.ex.catalog(None)) > 1
    fx.gw.intent = intent_json(documents=["D1", "D2", "D3", "D7"], needs=["warranty period", "other thing"])
    result = fx.ex.ask("Which law governs zqashworth?", scope=scope)
    prompt = fx.gw.generate_calls[0]["prompt"]
    assert "ASHWORTH" in prompt and "ORION" not in prompt and "TAMARIND" not in prompt and prompt.count(" | ") <= 4
    assert len(result.record["chosen"]) == 1 and "ASHWORTH" in result.record["chosen"][0]
    assert fx.hybrid and all(h["scope"] == ["ev_p"] for h in fx.hybrid)  # retrieval and recovery stay inside
    assert all(c.source_display_name.endswith("PROMOTION AGREEMENT AND NANTZ COMMUNICATIONS, INC..txt") for c in result.citations)
    assert result.record["catalog_size"] == 1


def test_no_document_identified_keeps_the_whole_allowed_set_only(fx):
    fx.gw.intent = intent_json(documents=["D99"])
    result = fx.ex.ask("Which law governs zqashworth?")
    assert result.record["whole_catalog"] is True and len(result.record["chosen"]) == result.record["catalog_size"]
    assert all(h["scope"] is not None and len(h["scope"]) == result.record["catalog_size"] for h in fx.hybrid)


def test_an_empty_scope_answers_without_any_call(fx):
    scope = QueryScope.for_documents(["doc_nonexistent"])
    result = fx.ex.ask("Which law governs?", scope=scope)
    assert result.abstained and result.answer == ABSTENTION_PHRASE and result.calls["total"] == 0 and not fx.gw.generate_calls


# -- history ----------------------------------------------------------------------------------------------------------------


def test_history_goes_to_the_intent_call_only_and_the_standalone_question_is_used_after(fx):
    history = [ConversationTurn(question="Who is party A in zqashworth?", answer="Ashworth Brands.")]
    fx.gw.intent = intent_json(documents=[label(fx, "ASHWORTH")], question="Which law governs the zqashworth agreement?", simple=True)
    fx.ex.ask("Which law governs it?", history=history)
    intent_call, answer_call = fx.gw.generate_calls
    assert "Conversation so far" in intent_call["prompt"] and "Ashworth Brands." in intent_call["prompt"]
    assert "Conversation so far" not in answer_call["prompt"] and "Ashworth Brands." not in answer_call["prompt"]
    assert "Which law governs the zqashworth agreement?" in answer_call["prompt"] and "governs it?" not in answer_call["prompt"]
    assert "Conversation so far" not in intent_json() and fx.hybrid[0]["q"] == "Which law governs the zqashworth agreement?"
