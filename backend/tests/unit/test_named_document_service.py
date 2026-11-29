"""Named-document-first through the real `QueryService.ask`: real FTS5 + LanceDB over a
scratch library (the M-B1b one), fake embeddings, fake generation model."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.infra.inference.gateway import FakeInferenceGateway
from docket.infra.retrieval.hybrid import RankedChunk
from docket.infra.retrieval.resolver import EvidenceResolver
from docket.services.agent.run_context import current_boundary_ids, current_extra_queries, current_search_scope
from docket.services.query import named_document
from docket.services.query.classifier import QueryMode
from docket.services.query.scope import QueryScope
from docket.services.query.service import AMBIGUOUS_DOCUMENT_MESSAGE, UNKNOWN_DOCUMENT_MESSAGE, QueryService

from _doc_identity_library import Spy, build_library

ASHWORTH = "Under the Promotion Agreement with Nantz Communications, which law governs the agreement?"


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    spy = Spy(monkeypatch)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(flag="on", **kw):
        return QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=8, settings=Settings(named_document_first=flag, **kw))

    return SimpleNamespace(engine=migrated_sqlite_engine, gw=gw, spy=spy, svc=svc, sf=sf, table=table)


def ask(svc, q, scope=None, mode=QueryMode.FAST):
    return svc.ask(q, mode=mode, scope=scope)


def prompt(gw) -> str:
    return gw.generate_calls[-1]["prompt"]


def test_off_by_default_and_the_resolver_is_never_called(fx, monkeypatch):
    assert Settings().named_document_first == "off" and Settings().document_openings == 0

    def forbidden(*a, **k):
        raise AssertionError("named-document code ran with the flag off")

    monkeypatch.setattr(named_document, "resolve_in_library", forbidden)
    r = ask(fx.svc("off"), ASHWORTH)
    assert fx.spy.scopes() == [None] and fx.spy.calls[0]["query"] == ASHWORTH and r.doc_layer is None


def test_the_named_document_is_searched_alone_with_the_rest_of_the_question(fx):
    r = ask(fx.svc(), ASHWORTH)

    assert fx.spy.scopes() == [["ev_p"]]
    assert fx.spy.calls[0]["query"] == "which law governs the agreement?"
    assert r.doc_layer["named_document"] == {"status": "resolved", "version_ids": ["ev_p"]}
    assert r.scoped_to == ["ASHWORTH_05_01_2018-(D)-PROMOTION AGREEMENT AND NANTZ COMMUNICATIONS, INC..txt"]
    # The model still sees the whole question, the opening passage and nothing else.
    assert ASHWORTH in prompt(fx.gw) and "zqashworth" in prompt(fx.gw) and "Nantz Communications LLC" in prompt(fx.gw)
    assert "zqsone" not in prompt(fx.gw) and "zqorionplain" not in prompt(fx.gw)
    assert all(g.evidence_version_id == "ev_p" for g in r.evidence_grants)


def test_both_searches_with_the_short_and_the_full_question(fx):
    ask(fx.svc("both"), ASHWORTH)

    assert fx.spy.scopes() == [["ev_p"]]
    assert fx.spy.calls[0]["query"] == "which law governs the agreement?"
    assert fx.spy.calls[0]["extra_queries"] == [ASHWORTH]


def test_a_party_only_in_a_superseded_version_is_refused_without_search_or_model(fx):
    r = ask(fx.svc(), "Under the Distribution Agreement with Rowan Holdings, when may a party terminate?")

    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE and r.abstention_reason == "SOURCE_UNAVAILABLE"
    assert fx.spy.calls == [] and fx.gw.generate_calls == [] and r.citations == [] and not r.evidence_grants


def test_the_named_document_outside_the_selection_is_not_replaced(fx):
    r = ask(fx.svc(), ASHWORTH, scope=QueryScope.for_folder("/lib/sub"))

    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE
    assert fx.spy.calls == [] and fx.gw.generate_calls == []
    assert "ASHWORTH" not in r.answer and "Nantz" not in r.answer


def test_inside_a_selection_the_choice_stays_inside_it(fx):
    r = ask(fx.svc(), "Under the Services Agreement with Hazelnut Systems, who may terminate?",
            scope=QueryScope.for_folder("/lib/sub"))

    assert fx.spy.scopes() == [["ev_h1"]]
    assert all(g.evidence_version_id == "ev_h1" for g in r.evidence_grants)


def test_near_duplicates_are_not_chosen_between(fx):
    r = ask(fx.svc(), "Under the Supply Agreement with Orion Works, what is the governing law?")

    assert r.abstained and r.answer == AMBIGUOUS_DOCUMENT_MESSAGE and r.abstention_reason == "NO_EVIDENCE"
    assert fx.spy.calls == [] and fx.gw.generate_calls == []


def test_the_eligible_copy_of_a_revoked_file_is_used_and_the_revoked_one_never(fx):
    r = ask(fx.svc(), "Under the Distribution Agreement with Quince Co, who may terminate?")

    assert fx.spy.scopes() == [["ev_twin"]]
    assert all(g.evidence_version_id == "ev_twin" for g in r.evidence_grants)


def test_a_question_naming_no_document_behaves_exactly_as_before(fx):
    q = "What does the Services Agreement say about termination?"
    ask(fx.svc("off"), q)
    off = {k: v for k, v in fx.spy.calls[0].items() if k not in ("engine", "gateway", "table", "manifest_guard")}
    off_prompt = prompt(fx.gw)
    fx.spy.calls.clear()
    r = ask(fx.svc(), q)
    on = {k: v for k, v in fx.spy.calls[0].items() if k not in ("engine", "gateway", "table", "manifest_guard")}

    assert on == off and prompt(fx.gw) == off_prompt and r.doc_layer is None


def test_a_resolver_failure_falls_back_to_the_ordinary_search(fx, monkeypatch):
    monkeypatch.setattr(named_document, "resolve_in_library", lambda *a, **k: 1 / 0)
    ask(fx.svc(), ASHWORTH)
    assert fx.spy.scopes() == [None] and fx.gw.generate_calls


def test_a_result_outside_the_scope_is_ignored(fx, monkeypatch):
    monkeypatch.setattr(named_document, "resolve_in_library",
                        lambda *a, **k: named_document.Resolution("resolved", ("ev_p",), ("x",), "q"))
    ask(fx.svc(), ASHWORTH, scope=QueryScope.for_folder("/lib/sub"))
    assert all("ev_p" not in (s or []) for s in fx.spy.scopes())


def test_openings_adds_each_retrieved_documents_first_passage_once(fx):
    ranked = [RankedChunk(chunk_id="ev_s1_1", score=1.0), RankedChunk(chunk_id="ev_s2_0", score=0.5)]

    out = fx.svc("off")._add_openings(ranked, ["ev_s1", "ev_s2"])

    assert [rc.chunk_id for rc in out] == ["ev_s1_1", "ev_s2_0", "ev_s1_0"]
    assert fx.svc("off")._add_openings(ranked, []) == ranked


def test_openings_never_widen_the_scope(fx):
    ask(fx.svc("off", document_openings=3), "Which law governs? Name the parties.",
        scope=QueryScope.for_folder("/lib/sub"))
    assert "Hazelnut Systems" in prompt(fx.gw)
    for outside in ("zqquince", "zqashworth", "zqorionplain", "zqsone"):
        assert outside not in prompt(fx.gw)


def test_agent_searches_and_reads_stay_inside_the_named_document(fx, monkeypatch):
    seen = {}

    class FakeAgent:
        def invoke(self, state, config=None):
            seen.update(scope=current_search_scope(), boundary=current_boundary_ids(), extra=current_extra_queries())
            return {**state, "messages": state["messages"]}

    svc = fx.svc()
    monkeypatch.setattr(svc, "_get_agent", lambda: FakeAgent())
    ask(svc, ASHWORTH, mode=QueryMode.AGENT)

    assert seen == {"scope": ["ev_p"], "boundary": ["ev_p"], "extra": ["which law governs the agreement?"]}


def test_agent_path_refuses_an_unknown_named_document_without_running(fx, monkeypatch):
    svc = fx.svc()
    monkeypatch.setattr(svc, "_get_agent", lambda: SimpleNamespace(invoke=lambda *a, **k: pytest.fail("agent ran")))
    r = ask(svc, "Under the Distribution Agreement with Rowan Holdings, who may terminate?", mode=QueryMode.AGENT)
    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE and r.mode == "agent"
