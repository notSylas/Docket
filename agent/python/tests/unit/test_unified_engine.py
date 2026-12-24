"""E5 unified answering engine: route selection, coverage with one retry, flag-off identity and the safeguards
that must still hold through it. Pure decision tests plus the real `QueryService.ask` over the synthetic library
(real FTS5 + LanceDB, fake embeddings, fake generation model)."""

from __future__ import annotations

from tests.unit._plain import plain

import json
from types import SimpleNamespace

import pytest
from _doc_identity_library import build_library
from test_identity_first_service import ASHWORTH, TWO, _documents, prompt

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import identity_first
from docket.intelligence.query import service as service_module
from docket.intelligence.query import table_rows, unified
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import UNKNOWN_DOCUMENT_MESSAGE, QueryService
from docket.intelligence.tables.query import TableOutcome

# -- pure route decisions ---------------------------------------------------------------------------------------


def decide(question, *, named=(), names=(), boundary=(), identity=None, eligible=None, structure=(), tables=(),
           gap=False, outside=False, scope_ids=None):
    eligible = eligible if eligible is not None else {"v_pdf": "/l/contract.pdf", "v_csv": "/l/orders.csv",
                                                       "v_xlsx": "/l/staff.xlsx", "v_pdf2": "/l/other.pdf"}
    return unified.decide(
        question, named_gap=gap, outside_scope=outside, scope_ids=scope_ids,
        named_groups=[tuple(g) for g in named], named_names=list(names), boundary_groups=[tuple(g) for g in boundary],
        resolve_identity=lambda: identity, eligible=eligible,
        has_structure=lambda v: v in structure, has_tables=lambda v: v in tables,
    )


def resolution(status, *groups, names=()):
    return identity_first.Resolution(status, tuple(tuple(g) for g in groups), tuple(names), "q")


def test_a_question_with_no_signal_takes_the_ordinary_text_route():
    plan = decide("What does the agreement say about termination?")
    assert plan.route == unified.ROUTE_TEXT and not plan.force_identity and not plan.force_fast


def test_one_named_document_takes_the_identity_route_and_turns_identity_first_on_for_that_question_only():
    plan = decide("Which law governs the Promotion Agreement with Nantz?",
                  identity=resolution("resolved", ["v_pdf"], names=["contract.pdf"]))
    assert plan.route == unified.ROUTE_IDENTITY and plan.force_identity and plan.documents == (("v_pdf",),)


def test_an_absent_or_ambiguous_named_document_keeps_the_identity_refusal_instead_of_other_documents():
    for status in ("unknown", "ambiguous"):
        plan = decide("Which law governs the Promotion Agreement with Nantz?", identity=resolution(status))
        assert plan.route == unified.ROUTE_IDENTITY and plan.force_identity and not plan.documents


def test_two_named_documents_take_the_multi_document_route_with_one_group_each():
    plan = decide("Compare notice periods in A and B", identity=resolution("resolved", ["v_pdf"], ["v_pdf2"], names=["a", "b"]))
    assert plan.route == unified.ROUTE_MULTI and plan.documents == (("v_pdf",), ("v_pdf2",)) and plan.force_fast


def test_two_files_named_by_file_name_or_selected_by_hand_are_also_a_comparison():
    by_name = decide("Compare contract.pdf and other.pdf", named=[["v_pdf"], ["v_pdf2"]], names=["contract.pdf", "other.pdf"])
    by_hand = decide("Compare them", boundary=[["v_pdf"], ["v_pdf2"]])
    assert by_name.route == by_hand.route == unified.ROUTE_MULTI and by_name.names == ("contract.pdf", "other.pdf")
    assert not by_name.force_identity


def test_a_table_operation_over_a_structured_csv_takes_the_table_route():
    plan = decide("What is the total Amount of orders in the North region?", structure={"v_csv"})
    assert plan.route == unified.ROUTE_TABLE


def test_a_csv_without_structured_evidence_is_never_sent_to_the_table_route():
    assert decide("What is the total Amount of orders in the North region?", structure=set()).route == unified.ROUTE_TEXT


def test_a_table_operation_is_not_attempted_for_a_contract_question_without_table_signal():
    plan = decide("Under the Collaboration Agreement, how long is the term?", structure={"v_csv", "v_pdf"}, tables={"v_pdf"},
                  named=[["v_pdf"]], scope_ids=["v_pdf"], eligible={"v_pdf": "/l/c.pdf"})
    assert plan.route == unified.ROUTE_TEXT


def test_a_pdf_table_question_scoped_to_one_document_takes_the_table_route():
    plan = decide("What royalty percentage applies to 7501 - 10,000 subscribers?", boundary=[["v_pdf"]],
                  structure={"v_pdf"}, tables={"v_pdf"})
    assert plan.route == unified.ROUTE_TABLE and plan.documents == (("v_pdf",),)


def test_a_numbered_clause_in_one_structured_document_takes_the_structured_route():
    plan = decide("What does Section 2.5 provide?", identity=resolution("resolved", ["v_pdf"], names=["c.pdf"]),
                  structure={"v_pdf"})
    assert plan.route == unified.ROUTE_STRUCTURED and plan.clauses == ("2.5",) and plan.force_identity


def test_a_numbered_clause_without_structured_evidence_falls_back_to_identity_or_text():
    named = decide("What does Section 2.5 provide?", identity=resolution("resolved", ["v_pdf"]), structure=set())
    assert named.route == unified.ROUTE_IDENTITY
    assert decide("What does Section 2.5 provide?", structure={"v_pdf"}).route == unified.ROUTE_TEXT  # no document


def test_a_named_gap_or_out_of_scope_file_is_left_to_the_ordinary_refusal():
    assert decide("x", gap=True, structure={"v_csv"}).route == unified.ROUTE_TEXT
    assert decide("x", outside=True).route == unified.ROUTE_TEXT


def test_decision_helpers():
    assert unified.clause_numbers("see Section 2.5 and clause 12.3(a), Article 4") == ["2.5", "12.3", "4"]
    assert unified.clause_numbers("version 2.5 released") == []
    assert unified.without_clause_refs("Under Section 4.2 of the Collaboration Agreement") == "Under the Collaboration Agreement"
    assert unified.clause_in_text("2.5", "2.5 Non-Compete") and not unified.clause_in_text("2.5", "12.5 Other")
    assert not unified.clause_in_text("2.5", "section 2.51")
    assert unified.row_identifiers("order SO-4037 and E-017") == ["SO-4037", "E-017"]
    assert unified.table_intent("How many orders have Status held?") and not unified.table_intent("Under the Agreement, who pays?")


# -- through QueryService.ask -------------------------------------------------------------------------------------


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    sf = get_session_factory(migrated_sqlite_engine)
    calls: list[dict] = []
    real = service_module.hybrid_search

    def spy(**kw):
        calls.append(kw)
        return real(**kw)

    monkeypatch.setattr(service_module, "hybrid_search", spy)

    def svc(unified_on=True, **kw):
        return QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf), top_k=8,
                            settings=Settings(unified_engine_enabled=unified_on, data_dir=tmp_path / "data", **kw))

    return SimpleNamespace(engine=migrated_sqlite_engine, gw=gw, svc=svc, sf=sf, calls=calls, tmp=tmp_path)


def scopes(fx):
    return [None if c.get("scope_version_ids") is None else list(c["scope_version_ids"]) for c in fx.calls]


def frozen(r):
    return (r.answer, [c.model_dump() for c in r.citations], r.abstained, r.validation_warnings, r.mode,
            r.abstention_reason, [g.model_dump() for g in r.evidence_grants], r.scoped_to, r.doc_layer)


def test_the_flag_is_off_by_default_and_unified_does_not_touch_the_verification_flags():
    assert Settings().unified_engine_enabled is False
    on = Settings(unified_engine_enabled=True)
    assert on.claim_verification_shadow is False and on.claim_verification_semantic is False
    assert on.table_query_enabled is False and on.doc_identity_routing == "off" and on.structured_evidence is False


def test_flag_off_never_plans_and_answers_exactly_as_before(fx, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("unified code ran with the flag off")

    for name in ("decide", "requirements", "assess"):
        monkeypatch.setattr(unified, name, forbidden)
    monkeypatch.setattr(identity_first, "resolve_in_library", forbidden)
    r = fx.svc(unified_on=False).ask(ASHWORTH, mode=QueryMode.FAST)
    assert r.unified is None and scopes(fx) == [None]
    assert json.dumps(r.model_dump(exclude={"latency_by_phase", "latency_s"}), default=str)


def test_the_text_route_is_the_flag_off_pipeline_with_a_diagnostic_added(fx):
    q = "What does the Services Agreement say about termination?"
    off = fx.svc(unified_on=False).ask(q, mode=QueryMode.FAST)
    off_prompt, off_calls, off_scopes = prompt(fx.gw), len(fx.gw.generate_calls), scopes(fx)
    fx.calls.clear()
    on = fx.svc().ask(q, mode=QueryMode.FAST)

    assert frozen(on) == frozen(off) and prompt(fx.gw) == off_prompt and scopes(fx) == off_scopes
    assert len(fx.gw.generate_calls) - off_calls == off_calls          # one generation each: routing added no model call
    assert on.unified["route"] == "text" and on.unified["executed"] == "text"


def test_routing_makes_no_model_call_for_any_route(fx):
    for question in (ASHWORTH, TWO, "What does the Services Agreement say about termination?"):
        before = len(fx.gw.generate_calls)
        fx.svc(unified_on=False).ask(question, mode=QueryMode.FAST)
        off = len(fx.gw.generate_calls) - before
        fx.svc().ask(question, mode=QueryMode.FAST)
        on = len(fx.gw.generate_calls) - before - off
        assert on == off                                                 # only the answering calls the default makes
    assert all(c.get("format") != "json" for c in fx.gw.generate_calls)


def test_a_named_document_takes_the_identity_route_without_changing_the_setting(fx):
    service = fx.svc()
    r = service.ask(ASHWORTH, mode=QueryMode.FAST)

    assert scopes(fx) == [["ev_p"]] and r.unified["route"] == "identity" and r.unified["executed"] == "identity"
    assert r.unified["coverage"]["required"] == 1 and r.unified["coverage"]["complete"]
    assert r.doc_layer["identity_first"]["version_ids"] == ["ev_p"]
    assert service._settings.doc_identity_routing == "off"
    fx.calls.clear()
    fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)                          # a later question is not influenced
    other = fx.svc().ask("What does the Services Agreement say about termination?", mode=QueryMode.FAST)
    assert other.unified["route"] == "text" and other.doc_layer is None


def test_a_comparison_reports_separate_coverage_per_document_and_runs_on_the_fast_path(fx):
    r = fx.svc().ask(TWO)                                                # classifier alone would not matter: no history

    assert r.unified["route"] == "multi_document" and r.mode == "fast"
    items = r.unified["coverage"]["items"]
    assert [i["found"] for i in items] == [True, True] and r.unified["coverage"]["retry_used"] is False
    assert sorted(scopes(fx), key=str) == [["ev_h2"], ["ev_p"]]
    assert len({i["label"] for i in items}) == 2                         # two documents, never merged into one entry


def test_a_comparison_the_classifier_would_send_to_the_agent_moves_to_the_fast_path_when_mode_is_not_forced(fx):
    q = "Compare the Promotion Agreement with Nantz Communications and the Master License Agreement with Hazelnut Systems."
    plain = fx.svc(unified_on=False)
    # The agent itself is a stand-in: only which path was chosen is under test, and the real one asks the model.
    plain._get_agent = lambda: SimpleNamespace(invoke=lambda state, config=None: {**state, "messages": state["messages"]})
    assert plain.ask(q).mode == "agent"
    assert fx.svc().ask(q).mode == "fast"


def test_an_explicit_agent_request_is_respected(fx, monkeypatch):
    service = fx.svc()
    monkeypatch.setattr(service, "_get_agent", lambda: SimpleNamespace(invoke=lambda state, config=None: {**state, "messages": state["messages"]}))
    plan = service._unified_plan(ASHWORTH, QueryMode.AGENT, True, None)
    assert plan.route == unified.ROUTE_TEXT and "agent" in plan.reason


def test_a_follow_up_with_history_is_left_to_the_ordinary_path(fx):
    from docket.intelligence.query.conversation import ConversationTurn

    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, history=[ConversationTurn(question="hi", answer="hello")])
    assert r.unified is None


def test_a_planning_failure_uses_the_ordinary_path(fx, monkeypatch):
    monkeypatch.setattr(unified, "decide", lambda *a, **k: 1 / 0)
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert r.unified["route"] == "text" and "failed" in r.unified["reason"] and r.answer


def test_no_extra_documents_are_searched_beyond_the_selected_scope(fx):
    r = fx.svc().ask(TWO, mode=QueryMode.FAST, scope=QueryScope.for_folder("/lib/sub"))
    # the Promotion Agreement lies outside the folder: refused, nothing searched, nothing substituted
    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE and fx.calls == []


# -- coverage, retry, no scope widening -------------------------------------------------------------------------


def multi_plan(*groups):
    return unified.RoutePlan(unified.ROUTE_MULTI, "t", documents=tuple(groups), names=tuple(f"doc{i}" for i in range(len(groups))))


def test_a_missing_document_gets_exactly_one_targeted_retry_inside_its_own_versions(fx):
    service = fx.svc()
    have = service._resolver.resolve_many(["ev_p_0"])
    resolved, protected, info = service._unified_cover(multi_plan(("ev_p",), ("ev_h2",)), "which law?", None, have, None, [])

    cov = info["coverage"]
    assert cov["retry_used"] and cov["complete"] and cov["found"] == 2
    assert scopes(fx) == [["ev_h2"]]                                     # one search, inside the missing document only
    assert {e.evidence_version_id for e in resolved} == {"ev_p", "ev_h2"} and protected


def test_when_the_retry_finds_nothing_the_gap_is_reported_and_no_second_retry_is_made(fx, monkeypatch):
    service = fx.svc()
    searches = []
    monkeypatch.setattr(service, "_hybrid", lambda *a, **k: searches.append(a) or [])
    have = service._resolver.resolve_many(["ev_p_0"])
    resolved, _, info = service._unified_cover(multi_plan(("ev_p",), ("ev_h2",)), "which law?", None, have, None, [])

    assert len(searches) == 1 and info["coverage"]["retry_used"] and not info["coverage"]["complete"]
    assert info["coverage"]["items"][1]["found"] is False and resolved == have   # nothing was fabricated or swapped in


def test_the_retry_never_leaves_the_authorized_scope(fx, monkeypatch):
    service = fx.svc()
    searches = []
    monkeypatch.setattr(service, "_hybrid", lambda *a, **k: searches.append(a) or [])
    have = service._resolver.resolve_many(["ev_p_0"])
    _, _, info = service._unified_cover(multi_plan(("ev_p",), ("ev_h2",)), "q", None, have, ["ev_p"], [])
    assert searches == [] and info["coverage"]["items"][1]["found"] is False


def test_nothing_is_retried_when_coverage_is_already_complete(fx):
    service = fx.svc()
    have = service._resolver.resolve_many(["ev_p_0", "ev_h2_0"])
    _, _, info = service._unified_cover(multi_plan(("ev_p",), ("ev_h2",)), "q", None, have, None, [])
    assert fx.calls == [] and info["coverage"]["retry_used"] is False


def test_a_missing_cited_clause_is_retried_once_and_reported_if_still_missing(fx):
    service = fx.svc()
    plan = unified.RoutePlan(unified.ROUTE_STRUCTURED, "t", documents=(("ev_p",),), clauses=("9.9",), names=("doc",))
    have = service._resolver.resolve_many(["ev_p_0"])
    _, _, info = service._unified_cover(plan, "What does Section 9.9 provide?", None, have, ["ev_p"], [])
    items = info["coverage"]["items"]
    assert [i["kind"] for i in items] == ["document", "clause"] and items[1]["found"] is False
    assert len(fx.calls) == 1 and info["coverage"]["retry_used"]


# -- structured and table routes ---------------------------------------------------------------------------------


def stub_structure(fx, version_id):
    from docket.knowledge.evidence.store import ContentAddressedStore
    from docket.knowledge.evidence.structure_store import structure_path
    from docket.documents.parsing.structure import SCHEMA_VERSION

    path = structure_path(ContentAddressedStore(fx.tmp / "data" / "evidence_store"), version_id, SCHEMA_VERSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": "docket.structure", "tables": []}))


def test_a_cited_clause_is_added_whole_as_ordinary_citable_evidence(fx, monkeypatch):
    service = fx.svc()
    stub_structure(fx, "ev_p")
    clause_text = service._resolver.resolve("ev_p_1")
    seen = {}

    class FakeReader:
        def __init__(self, *a, **k): ...

        def sections(self, versions, *, number=None, title=None):
            seen["versions"], seen["number"] = list(versions), number
            return [SimpleNamespace(evidence=[clause_text], complete=True)]

    monkeypatch.setattr(service_module, "StructureReader", FakeReader)
    fx.gw.canned_response = f"Ohio. {clause_text.citation_label}"
    r = service.ask("Under Section 4.2 of the Promotion Agreement with Nantz Communications, which law governs?", mode=QueryMode.FAST)

    assert r.unified["route"] == "structured" and r.unified["structured"] == {"sections": 1, "passages": 1}
    assert seen == {"versions": ["ev_p"], "number": "4.2"}
    assert [c.chunk_id for c in r.citations] == ["ev_p_1"] and not r.abstained
    assert [g.chunk_id for g in r.evidence_grants] == ["ev_p_1"]


def test_structured_evidence_unavailable_falls_back_to_retrieval_without_claiming_it(fx, monkeypatch):
    service = fx.svc()
    stub_structure(fx, "ev_p")
    monkeypatch.setattr(service_module, "StructureReader", lambda *a, **k: SimpleNamespace(sections=lambda *a, **k: 1 / 0))
    r = service.ask("Under Section 4.2 of the Promotion Agreement with Nantz Communications, which law governs?", mode=QueryMode.FAST)
    assert r.unified["structured"].get("error") is True and r.answer
    # the ordinary authorized search ran, plus the single coverage retry for the clause that stayed missing
    assert scopes(fx) == [["ev_p"], ["ev_p"]] and r.unified["coverage"]["retry_used"] is True


def table_plan():
    return unified.RoutePlan(unified.ROUTE_TABLE, "t")


def test_a_table_answer_is_used_and_recorded_with_its_own_citations(fx, monkeypatch):
    service = fx.svc()
    evidence = service._resolver.resolve("ev_p_1")
    outcome = TableOutcome("answered", {"status": "answered", "result": "5"}, f"The total is 5. {evidence.citation_label}", [evidence])
    monkeypatch.setattr(service, "_unified_plan", lambda *a, **k: table_plan())
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: outcome))
    monkeypatch.setattr(service_module, "TableEngine", lambda *a, **k: None)
    r = service.ask("What is the total?", mode=QueryMode.FAST)

    assert r.unified["route"] == "table" and r.unified["executed"] == "table" and r.table_query["status"] == "answered"
    assert [c.chunk_id for c in r.citations] == ["ev_p_1"] and fx.gw.generate_calls == []


def test_a_table_refusal_is_kept_and_an_unsupported_table_falls_back_to_ordinary_retrieval(fx, monkeypatch):
    service = fx.svc()
    monkeypatch.setattr(service, "_unified_plan", lambda *a, **k: table_plan())
    monkeypatch.setattr(service_module, "TableEngine", lambda *a, **k: None)
    limit = TableOutcome("limitation", {"status": "limitation"}, "Two rows have no value, so no total is given.", [])
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: limit))
    r = service.ask("What is the total?", mode=QueryMode.FAST)
    assert r.abstained and r.answer == limit.answer and r.unified["executed"] == "table" and fx.gw.generate_calls == []

    fallback = TableOutcome("fallback", {"status": "fallback", "refusal": {"code": "no_plan"}})
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: fallback))
    r = service.ask("What is the total?", mode=QueryMode.FAST)
    assert r.unified["executed"] == "text" and r.unified["fell_back_from"] == "table" and fx.gw.generate_calls


# -- safeguards that must hold through the unified path ---------------------------------------------------------


def labels(fx, *chunk_ids):
    return [EvidenceResolver(fx.sf).resolve(c).citation_label for c in chunk_ids]


def test_an_uncited_answer_is_still_refused_through_the_unified_path(fx):
    fx.gw.canned_response = "Ohio law governs, with no citation at all."
    off = fx.svc(unified_on=False).ask(ASHWORTH, mode=QueryMode.FAST)
    on = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert on.abstained == off.abstained and on.answer == off.answer and on.citations == off.citations


def test_a_citation_that_was_not_in_the_evidence_is_still_rejected(fx):
    fx.gw.canned_response = "Ohio law governs. [Supply.txt #chk_notreal12]"
    on = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert on.abstained and not on.citations and not on.evidence_grants


def test_a_valid_citation_is_kept_and_granted_only_inside_the_document(fx):
    label = labels(fx, "ev_p_1")[0]
    fx.gw.canned_response = f"Ohio law. {label}"
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert [c.chunk_id for c in r.citations] == ["ev_p_1"] and [g.evidence_version_id for g in r.evidence_grants] == ["ev_p"]


def test_a_damaged_table_row_is_still_refused_not_answered(fx, monkeypatch):
    label = labels(fx, "ev_p_1")[0]
    row = SimpleNamespace(source="Promotion.txt", label=label)
    damaged = table_rows.NamedRows(damaged=(("ROW-1", row),))
    monkeypatch.setattr(table_rows, "named_rows", lambda question, chunks: damaged)
    monkeypatch.setattr(table_rows, "note", lambda named: "")
    fx.gw.canned_response = "ROW-1 is 99. " + label
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert "can't give reliable values for ROW-1" in r.answer and "99" not in plain(r.answer)
    assert fx.gw.generate_calls == []                                    # no model-written value reached the answer


def test_an_unavailable_source_is_still_refused_without_search_or_model(fx):
    r = fx.svc().ask("Under the Distribution Agreement with Rowan Holdings, when may a party terminate?", mode=QueryMode.FAST)
    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE and r.abstention_reason == "SOURCE_UNAVAILABLE"
    assert fx.calls == [] and fx.gw.generate_calls == [] and r.unified["route"] == "identity"


def test_a_superseded_or_revoked_version_is_never_the_one_searched(fx):
    fx.svc().ask("Under the Distribution Agreement with Quince Co, who may terminate?", mode=QueryMode.FAST)
    assert scopes(fx) == [["ev_twin"]]


def test_a_hand_selected_scope_is_never_widened_by_the_route(fx):
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, scope=_documents(fx, "ev_h1"))
    assert all(s == ["ev_h1"] for s in scopes(fx)) and all(g.evidence_version_id == "ev_h1" for g in r.evidence_grants)


def test_the_named_folder_outside_scope_refusal_is_unchanged(fx):
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, scope=QueryScope.for_folder("/lib/sub"))
    assert r.abstained and r.answer == UNKNOWN_DOCUMENT_MESSAGE and fx.calls == [] and fx.gw.generate_calls == []


# -- verification stays optional and independent ----------------------------------------------------------------


def test_the_semantic_verifier_is_not_run_by_the_unified_flag(fx):
    label = labels(fx, "ev_p_1")[0]
    fx.gw.canned_response = f"Governing law is Ohio. {label}"
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert r.claim_verification is None and len(fx.gw.generate_calls) == 1


def test_shadow_alone_is_deterministic_and_the_semantic_flag_is_the_only_way_to_add_model_calls(fx):
    label = labels(fx, "ev_p_1")[0]
    fx.gw.canned_response = f"Governing law is Ohio. {label}"
    shadow = fx.svc(claim_verification_shadow=True).ask(ASHWORTH, mode=QueryMode.FAST)
    assert shadow.claim_verification is not None and len(fx.gw.generate_calls) == 1
    off = fx.svc(claim_verification_shadow=False).ask(ASHWORTH, mode=QueryMode.FAST)
    assert off.claim_verification is None
    assert shadow.answer == off.answer and shadow.citations == off.citations and shadow.abstained == off.abstained


# -- E6: a duplicated PDF heading no longer ends the question, every other limitation still does ----------------


def _limit(code, operation="lookup", document="Franchise.pdf"):
    record = {"status": "limitation", "refusal": {"code": code}, "plan": {"operation": operation}}
    return TableOutcome("limitation", record, "No figure is given.", [], document=document)


def test_a_duplicated_pdf_heading_on_a_lookup_falls_back_to_the_text_path_under_unified(fx, monkeypatch):
    service = fx.svc()
    monkeypatch.setattr(service, "_unified_plan", lambda *a, **k: table_plan())
    monkeypatch.setattr(service_module, "TableEngine", lambda *a, **k: None)
    outcome = _limit("ambiguous_column")
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: outcome))
    r = service.ask("On what page does the TRAINING section start?", mode=QueryMode.FAST)
    assert r.answer != outcome.answer and r.unified["executed"] == "text" and r.unified["fell_back_from"] == "table"
    assert r.table_query["fallback_from"] == "ambiguous_pdf_header" and fx.gw.generate_calls


@pytest.mark.parametrize("code", [
    "ambiguous_row", "ambiguous_table", "incompatible_units", "missing_values", "malformed_values",
    "incomplete_data", "unverified_data", "summary_rows", "too_large",
])
def test_every_other_limitation_stays_a_terminal_refusal_under_unified(fx, monkeypatch, code):
    service = fx.svc()
    monkeypatch.setattr(service, "_unified_plan", lambda *a, **k: table_plan())
    monkeypatch.setattr(service_module, "TableEngine", lambda *a, **k: None)
    outcome = _limit(code)
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: outcome))
    r = service.ask("What is the total?", mode=QueryMode.FAST)
    assert r.abstained and r.answer == outcome.answer and r.unified["executed"] == "table" and fx.gw.generate_calls == []


@pytest.mark.parametrize("operation,document", [("sum", "Franchise.pdf"), ("average", "Franchise.pdf"),
                                                ("lookup", "staff.csv"), ("lookup", "book.xlsx")])
def test_a_duplicated_heading_is_terminal_for_arithmetic_and_for_csv_xlsx(fx, monkeypatch, operation, document):
    service = fx.svc()
    monkeypatch.setattr(service, "_unified_plan", lambda *a, **k: table_plan())
    monkeypatch.setattr(service_module, "TableEngine", lambda *a, **k: None)
    outcome = _limit("ambiguous_column", operation, document)
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: outcome))
    r = service.ask("What is the total?", mode=QueryMode.FAST)
    assert r.abstained and r.unified["executed"] == "table" and fx.gw.generate_calls == []


def test_the_soft_fallback_is_off_outside_the_unified_route():
    assert unified.soft_header_refusal(_limit("ambiguous_column"), True) is True
    assert unified.soft_header_refusal(_limit("ambiguous_column"), False) is False


def test_a_numeric_table_limitation_is_never_handed_to_the_text_path_even_for_a_pdf_lookup(fx, monkeypatch):
    service = fx.svc()
    monkeypatch.setattr(service, "_unified_plan", lambda *a, **k: table_plan())
    monkeypatch.setattr(service_module, "TableEngine", lambda *a, **k: None)
    outcome = _limit("ambiguous_column")
    outcome.record["contract"] = {"class": "ambiguous_data", "numeric": True}
    monkeypatch.setattr(service_module, "TableQuery", lambda *a, **k: SimpleNamespace(run=lambda *x, **y: outcome))
    r = service.ask("What was the total?", mode=QueryMode.FAST)
    assert r.abstained and r.answer == outcome.answer and r.unified["executed"] == "table"
    assert r.unified["table_contract"] == "ambiguous_data" and fx.gw.generate_calls == []
