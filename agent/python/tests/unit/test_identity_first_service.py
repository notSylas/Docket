"""Identity-first retrieval through the real `QueryService.ask`: real FTS5 + LanceDB over a
scratch library (the M-B1b one), fake embeddings, fake generation model."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.intelligence.agent.run_context import current_boundary_ids, current_extra_queries, current_search_scope
from docket.knowledge.documents import identity_first
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import AMBIGUOUS_DOCUMENT_MESSAGE, UNKNOWN_DOCUMENT_MESSAGE, QueryService
from docket.knowledge.sources.documents import document_id_for

from _doc_identity_library import NAME, Spy, build_library

ASHWORTH = "Under the Promotion Agreement with Nantz Communications, which law governs the agreement?"
TWO = ("Under the Promotion Agreement with Nantz Communications and the Master License Agreement with "
       "Hazelnut Systems, which law governs?")


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    spy = Spy(monkeypatch)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(flag="first", **kw):
        return QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=8, settings=Settings(doc_identity_routing=flag, **kw))

    return SimpleNamespace(engine=migrated_sqlite_engine, gw=gw, spy=spy, svc=svc, sf=sf, table=table)


def ask(svc, q, scope=None, mode=QueryMode.FAST):
    return svc.ask(q, mode=mode, scope=scope)


def _documents(fx, version_id):
    """A hand-picked document scope for one version of the library."""
    with fx.engine.connect() as c:
        source, path = c.execute(text("SELECT source_id, file_path FROM evidence_versions WHERE id=:v"),
                                 {"v": version_id}).one()
    return QueryScope.for_documents([document_id_for(source, path)])


def prompt(gw) -> str:
    return gw.generate_calls[-1]["prompt"]


def calls(spy):
    return [{k: v for k, v in c.items() if k not in ("engine", "gateway", "table", "manifest_guard")}
            for c in spy.calls]


@pytest.mark.parametrize("flag", ["off", "on"])
def test_the_resolver_never_runs_unless_the_flag_says_first(fx, monkeypatch, flag):
    assert Settings().doc_identity_routing == "off"

    def forbidden(*a, **k):
        raise AssertionError("identity-first code ran")

    for name in ("resolve_in_library", "identity_passages", "versions_of", "asks_parties"):
        monkeypatch.setattr(identity_first, name, forbidden)
    ask(fx.svc(flag), ASHWORTH)
    ask(fx.svc(flag), "Which law governs? Name the parties.")
    assert fx.spy.calls[0]["query"] == ASHWORTH and fx.spy.scopes()[0] is None


def test_first_does_not_require_the_document_layer(fx):
    assert Settings(doc_identity_routing="first").documents_build_enabled is False
    with fx.engine.begin() as c:
        c.execute(text("DELETE FROM document_fields"))
        c.execute(text("DELETE FROM documents"))
    ask(fx.svc(), ASHWORTH)
    assert fx.spy.scopes() == [["ev_p"]]


def test_the_named_document_is_searched_alone_with_the_rest_of_the_question(fx):
    r = ask(fx.svc(), ASHWORTH)

    assert fx.spy.scopes() == [["ev_p"]]
    assert fx.spy.calls[0]["query"] == "which law governs the agreement?"
    assert r.doc_layer["identity_first"]["version_ids"] == ["ev_p"]
    assert r.scoped_to == [NAME["ev_p"]]
    # The model still sees the whole question, the passage naming the parties, and nothing from elsewhere.
    assert ASHWORTH in prompt(fx.gw) and "zqashworth" in prompt(fx.gw) and "Nantz Communications LLC" in prompt(fx.gw)
    assert "zqsone" not in prompt(fx.gw) and "zqorionplain" not in prompt(fx.gw)


def test_citations_keep_stored_ids_and_grants_stay_inside_the_document(fx):
    label = EvidenceResolver(fx.sf).resolve("ev_p_1").citation_label
    fx.gw.canned_response = f"Ohio law. {label}"
    r = ask(fx.svc(), ASHWORTH)

    assert [(c.chunk_id, c.citation_label) for c in r.citations] == [("ev_p_1", label)]
    assert [(g.chunk_id, g.evidence_version_id) for g in r.evidence_grants] == [("ev_p_1", "ev_p")]


def test_two_named_documents_are_each_searched_and_both_reach_the_model(fx):
    r = ask(fx.svc(), TWO)

    assert sorted(fx.spy.scopes()) == [["ev_h2"], ["ev_p"]]
    assert "zqashworth" in prompt(fx.gw) and "zqhaztwo" in prompt(fx.gw)
    assert "zqhazone" not in prompt(fx.gw) and "zqsone" not in prompt(fx.gw)
    assert sorted(r.doc_layer["identity_first"]["version_ids"]) == ["ev_h2", "ev_p"]


def test_a_party_only_in_a_superseded_version_is_refused_without_search_or_model(fx):
    r = ask(fx.svc(), "Under the Distribution Agreement with Rowan Holdings, when may a party terminate?")

    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE and r.abstention_reason == "SOURCE_UNAVAILABLE"
    assert fx.spy.calls == [] and fx.gw.generate_calls == [] and r.citations == [] and not r.evidence_grants


def test_the_named_document_outside_a_selected_folder_is_not_replaced(fx):
    r = ask(fx.svc(), ASHWORTH, scope=QueryScope.for_folder("/lib/sub"))

    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE
    assert fx.spy.calls == [] and fx.gw.generate_calls == []
    assert "ASHWORTH" not in r.answer and "Nantz" not in r.answer


def test_documents_picked_by_hand_are_searched_even_if_the_question_names_something_else(fx):
    r = ask(fx.svc(), ASHWORTH, scope=_documents(fx, "ev_h1"))

    assert r.answer != UNKNOWN_DOCUMENT_MESSAGE
    assert fx.spy.scopes() and all(s == ["ev_h1"] for s in fx.spy.scopes())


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


def test_asking_for_parties_adds_each_retrieved_documents_party_passage_after_the_evidence(fx):
    q = "Which law governs? Name the parties."
    ask(fx.svc("off"), q)
    off_calls, off_prompt = calls(fx.spy), prompt(fx.gw)
    fx.spy.calls.clear()
    r = ask(fx.svc(), q)

    assert calls(fx.spy) == off_calls                                   # the search itself is unchanged
    retrieved = off_prompt.split("Context:\n")[1].split("\n\nQuestion:")[0]
    assert prompt(fx.gw).split("Context:\n")[1].startswith(retrieved)   # nothing retrieved is moved or dropped
    assert r.doc_layer["identity_first"]["identity_passages"] > 0
    assert prompt(fx.gw).count("made and entered into") > off_prompt.count("made and entered into")


def test_party_passages_never_leave_the_selected_scope(fx):
    ask(fx.svc(), "Which law governs? Name the parties.", scope=QueryScope.for_folder("/lib/sub"))

    assert "Hazelnut Systems" in prompt(fx.gw)
    for outside in ("Quince", "Ashworth", "Orion", "Tamarind"):
        assert outside not in prompt(fx.gw)


def test_a_question_naming_no_document_behaves_exactly_as_before(fx):
    q = "What does the Services Agreement say about termination?"
    ask(fx.svc("off"), q)
    off, off_prompt = calls(fx.spy), prompt(fx.gw)
    fx.spy.calls.clear()
    r = ask(fx.svc(), q)

    assert calls(fx.spy) == off and prompt(fx.gw) == off_prompt and r.doc_layer is None


def test_a_resolver_failure_falls_back_to_the_ordinary_search(fx, monkeypatch):
    monkeypatch.setattr(identity_first, "resolve_in_library", lambda *a, **k: 1 / 0)
    ask(fx.svc(), ASHWORTH)
    assert fx.spy.scopes() == [None] and fx.gw.generate_calls


def test_a_result_outside_the_scope_is_ignored(fx, monkeypatch):
    monkeypatch.setattr(identity_first, "resolve_in_library",
                        lambda *a, **k: identity_first.Resolution("resolved", (("ev_p",),), ("x",), "q"))
    ask(fx.svc(), ASHWORTH, scope=QueryScope.for_folder("/lib/sub"))
    assert fx.spy.scopes() and all("ev_p" not in (s or []) for s in fx.spy.scopes())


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


# -- party citations through the service ----------------------------------------------------------------------


def labels(fx, *chunk_ids):
    resolver = EvidenceResolver(fx.sf)
    return [resolver.resolve(c).citation_label for c in chunk_ids]


@pytest.mark.without_publication_gate
def test_a_party_named_but_cited_only_to_the_law_passage_gets_the_party_citation(fx):
    law, parties = labels(fx, "ev_p_1", "ev_p_0")
    fx.gw.canned_response = f"Governing law is Ohio; Nantz Communications is a party. {law}"
    r = ask(fx.svc(), ASHWORTH)

    assert {c.chunk_id for c in r.citations} == {"ev_p_0", "ev_p_1"}
    assert r.answer.endswith(f"{law} {parties}") and not r.abstained
    assert sorted(g.chunk_id for g in r.evidence_grants) == ["ev_p_0", "ev_p_1"]


@pytest.mark.without_publication_gate
@pytest.mark.parametrize("flag", ["off", "on"])
def test_other_settings_never_add_a_citation(fx, flag):
    law = labels(fx, "ev_p_1")[0]
    fx.gw.canned_response = f"Nantz Communications is a party. {law}"
    # The folder scope keeps the cited passage retrieved without identity-first narrowing.
    r = ask(fx.svc(flag), "Promotion Agreement marker zqashworth governing law",
            scope=_documents(fx, "ev_p"))

    assert r.answer == fx.gw.canned_response and [c.chunk_id for c in r.citations] == ["ev_p_1"]


def test_an_uncited_or_abstaining_answer_gains_nothing(fx):
    fx.gw.canned_response = "Nantz Communications is a party."
    r = ask(fx.svc(), ASHWORTH)

    assert r.abstained and r.citations == []


@pytest.mark.without_publication_gate
def test_another_documents_party_passage_is_never_attached(fx):
    law = labels(fx, "ev_p_1")[0]
    fx.gw.canned_response = f"Hazelnut Systems is a party. {law}"
    r = ask(fx.svc(), "Which law governs? Name the parties.")

    assert [c.chunk_id for c in r.citations] == ["ev_p_1"] and r.answer == fx.gw.canned_response


# -- agent path -------------------------------------------------------------------------------------------------


def agent_reading(chunk_ids, answer, seen, tools=()):
    """A scripted agent: records its question, reads `chunk_ids` with real tool messages, then answers."""
    import json

    from langchain_core.messages import AIMessage, ToolMessage

    class Agent:
        def invoke(self, state, config=None):
            seen["question"] = state["messages"][-1].content
            seen["boundary"] = current_boundary_ids()
            msgs = list(state["messages"])
            for i, name in enumerate(tools):
                msgs.append(AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": f"x{i}"}]))
                msgs.append(ToolMessage(content=json.dumps({"error": "none"}), tool_call_id=f"x{i}"))
            for i, cid in enumerate(chunk_ids):
                msgs.append(AIMessage(content="", tool_calls=[{"name": "read_evidence", "args": {"chunk_id": cid}, "id": f"t{i}"}]))
                msgs.append(ToolMessage(content=json.dumps({"chunk_id": cid, "text": "x"}), tool_call_id=f"t{i}"))
            msgs.append(AIMessage(content=answer))
            return {**state, "messages": msgs}

    return Agent()


def run_agent(fx, monkeypatch, question, reads, answer, flag="first", tools=()):
    seen: dict = {}
    svc = fx.svc(flag)
    monkeypatch.setattr(svc, "_get_agent", lambda: agent_reading(reads, answer, seen, tools))
    return ask(svc, question, mode=QueryMode.AGENT), seen


@pytest.mark.parametrize("flag", ["off", "on", "first"])
def test_the_agents_own_question_is_never_changed(fx, monkeypatch, flag):
    _, seen = run_agent(fx, monkeypatch, ASHWORTH, ["ev_p_1"], "x", flag=flag)

    assert seen["question"] == ASHWORTH


def test_an_agent_answer_naming_an_unread_party_is_rewritten_with_its_passage(fx, monkeypatch):
    law, parties = labels(fx, "ev_p_1", "ev_p_0")
    fx.gw.canned_response = f"Nantz Communications is a party. {parties} Ohio law. {law}"
    r, seen = run_agent(fx, monkeypatch, ASHWORTH, ["ev_p_1"], f"Nantz Communications is a party. {law}")

    assert seen["boundary"] == ["ev_p"] and len(fx.gw.generate_calls) == 1
    assert "Nantz Communications LLC" in prompt(fx.gw) and "zqashworth" in prompt(fx.gw)
    assert "zqsone" not in prompt(fx.gw)
    assert {c.chunk_id for c in r.citations} == {"ev_p_0", "ev_p_1"} and not r.abstained


@pytest.mark.without_publication_gate
def test_an_agent_answer_that_needs_no_party_is_left_as_written(fx, monkeypatch):
    law = labels(fx, "ev_p_1")[0]
    r, _ = run_agent(fx, monkeypatch, ASHWORTH, ["ev_p_1"], f"The law is Ohio. {law}")

    assert fx.gw.generate_calls == [] and r.answer == f"The law is Ohio. {law}"


def test_a_party_passage_the_agent_never_saw_cannot_be_cited(fx, monkeypatch):
    law, parties = labels(fx, "ev_p_1", "ev_p_0")
    r, _ = run_agent(fx, monkeypatch, ASHWORTH, ["ev_p_1"], f"The law is Ohio. {law} {parties}", flag="first")

    assert r.abstained and r.citations == []                             # an unknown tag fails closed, as before


def test_two_documents_still_need_to_be_read_not_just_introduced(fx, monkeypatch):
    law = labels(fx, "ev_p_1")[0]
    fx.gw.canned_response = f"Rewritten. {law}"
    run_agent(fx, monkeypatch, TWO, ["ev_p_1"], f"Only one. {law}")

    assert fx.gw.generate_calls and "zqhaztwo" in prompt(fx.gw)          # the unread document was fetched


def test_a_library_party_question_is_rewritten_with_the_read_documents_party_passages(fx, monkeypatch):
    law, parties = labels(fx, "ev_p_1", "ev_p_0")
    fx.gw.canned_response = f"Ashworth Brands and Nantz Communications. {parties}"
    r, seen = run_agent(fx, monkeypatch, "Which law governs? Name the parties.", ["ev_p_1"], f"Unnamed. {law}")

    assert seen["question"] == "Which law governs? Name the parties."
    assert "made and entered into" in prompt(fx.gw) and "zqsone" not in prompt(fx.gw)
    assert [c.chunk_id for c in r.citations] == ["ev_p_0"]


def test_a_calculated_agent_answer_is_not_rewritten_and_gains_no_unseen_citation(fx, monkeypatch):
    law = labels(fx, "ev_p_1")[0]
    r, _ = run_agent(fx, monkeypatch, "Which law governs? Name the parties.", ["ev_p_1"],
                     f"Answer with Nantz Communications. {law}", tools=("calculate",))

    assert fx.gw.generate_calls == [] and [c.chunk_id for c in r.citations] == ["ev_p_1"]


def test_an_agent_that_read_nothing_gains_no_evidence(fx, monkeypatch):
    r, _ = run_agent(fx, monkeypatch, "Which law governs? Name the parties.", [], "Nantz Communications.")

    assert r.abstained and fx.gw.generate_calls == []
