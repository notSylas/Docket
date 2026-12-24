"""Experimental thinking-off eligibility policy (`intelligence/query/adaptive.py`): every rule, the eight recorded pilot
questions, length-independence, and the flag's effect through the real `QueryService.ask` (stub gateway)."""

from __future__ import annotations

import pytest
from _doc_identity_library import build_library
from test_identity_first_service import ASHWORTH, prompt
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.prompts.query import ADAPTIVE_QUOTE_NOTE, SYSTEM_PROMPT
from docket.intelligence.query import adaptive
from docket.intelligence.query.adaptive import thinking_decision
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.knowledge.sources.documents import document_id_for


def decide(q, route="identity", n_documents=1, n_passages=3, has_history=False):
    return thinking_decision(q, route=route, n_documents=n_documents, n_passages=n_passages, has_history=has_history)


PILOT_ELIGIBLE = [
    "What does Section 4 of the Apache License, Version 2.0 require regarding files that You have modified?",
    "Under section 4 of the GPL v3, what must you publish on each copy when conveying verbatim copies of the "
    "Program's source code?",
    "According to RFC 8259, are numeric values such as Infinity and NaN permitted in JSON?",
    "What are the four functions of the AI RMF Core?",
    "In the minutes of the March 2024 FOMC meeting, what happened to the unemployment rate in February?",
    "By how much did personal income increase in December 2023 according to the BEA release?",
]
PILOT_INELIGIBLE = [
    "Under the Apache License, Version 2.0, what terms apply to a Contribution that You intentionally submit, "
    "unless You explicitly state otherwise?",
    "In section 8 of the GNU General Public License version 3, if the copyright holder has not notified you of the "
    "violation, after how many days is your license reinstated?",
]


@pytest.mark.parametrize("q", PILOT_ELIGIBLE)
def test_pilot_eligible_questions(q):
    d = decide(q)
    assert d.eligible and d.reasons == [], d.reasons
    assert decide(q, route="text").eligible


@pytest.mark.parametrize("q", PILOT_INELIGIBLE)
def test_pilot_ineligible_controls(q):
    d = decide(q)
    assert not d.eligible and any(r.startswith("condition:") for r in d.reasons)


@pytest.mark.parametrize("kw,code", [
    ({"route": "table"}, "route:table"), ({"route": "multi_document"}, "route:multi_document"),
    ({"route": "agent"}, "route:agent"), ({"route": "structured"}, "route:structured"),
    ({"n_documents": 2}, "documents:2"), ({"n_documents": 0}, "documents:0"),
    ({"n_passages": 0}, "no_passages"), ({"has_history": True}, "history"),
])
def test_context_rules(kw, code):
    d = decide("What is the governing law?", **kw)
    assert not d.eligible and code in d.reasons


@pytest.mark.parametrize("q", [
    "What is the term and what is the fee?", "What is the term? What is the fee?",
    "What is the term as well as the notice period?", "Who signed it and when?",
])
def test_rule3_single_fact(q):
    assert "multiple_asks" in decide(q).reasons


@pytest.mark.parametrize("word", [
    "if", "unless", "except", "excluding", "otherwise", "provided", "not", "no", "without", "only when",
    "other than", "in the event", "fails to", "has not", "never", "whether",
])
def test_rule4_condition_words(word):
    d = decide(f"What is the fee {word} the contract renews?")
    assert not d.eligible and any(r.startswith("condition:") for r in d.reasons)


@pytest.mark.parametrize("q", ["What doesn't the lease cover?", "Why can't the tenant leave?", "What is the fee? Isn't it 5?"])
def test_rule4_contractions(q):
    assert any(r.startswith("condition:") for r in decide(q).reasons)


@pytest.mark.parametrize("word", ["compare", "versus", "both", "each of", "all of", "summarize", "explain why"])
def test_rule5_comparison(word):
    d = decide(f"What is the fee, {word} the parties?")
    assert not d.eligible and any(r.startswith("comparison:") for r in d.reasons)


def test_rule5_each_and_difference():
    assert any(r.startswith("comparison:") for r in decide("What is the fee for each party?").reasons)
    assert any(r.startswith("comparison:") for r in decide("What is the difference between the fees?").reasons)
    assert decide("What must appear on each copy?").eligible  # locative "on each <noun>" (pilot question)


@pytest.mark.parametrize("q", [
    "What is the sum of the fees?", "What is the total fee?", "What is the average fee?", "What percent is the fee?",
    "How many more days are allowed?", "Calculate the fee.", "How many clauses include a penalty?",
    "What is the 5% fee?",
])
def test_rule6_numeric(q):
    assert any(r.startswith("numeric:") for r in decide(q).reasons)


@pytest.mark.parametrize("q", ["Why is the fee 5?", "How does the renewal work?", "Describe the renewal.", "Renewal terms"])
def test_rule7_not_lookup(q):
    assert any(r.startswith("not_lookup") for r in decide(q).reasons)


@pytest.mark.parametrize("q", ["What is the fee?", "Who is the landlord?", "Is the fee 5 dollars?", "List the parties.",
                               "How many days is the notice period?"])
def test_rule7_lookup(q):
    assert decide(q).eligible


def test_length_is_never_a_signal():
    short = "What is the governing law?"
    long = ("In the master services agreement between the two parties as amended on the first of March and "
            "executed in the presence of the named witnesses at the registered office, what is the governing law?")
    assert decide(short).eligible and decide(long).eligible
    # equal length to an eligible question, but with an exception word
    base = "What law governs the agreement in the state?"
    same_len = "What law governs the agreement unless stated?"[: len(base)]
    padded = ("What law governs the agreement unless it " + "x" * len(base))[: len(base)]
    assert len(padded) == len(base) and not decide(padded).eligible
    assert not decide("Is it not so?").eligible          # very short, with "not"
    assert same_len


def test_quotation_warning_helper():
    passages = ["The Licensee shall pay the annual fee within thirty days of invoice."]
    ok = 'It says "shall pay the annual fee within thirty days" [a].'
    assert adaptive.quote_warning(ok, passages) is None
    assert adaptive.quote_warning('It says "SHALL pay the Annual fee, within thirty days!" [a]', passages) is None
    bad = 'It says "shall pay the monthly fee within ten days" [a].'
    assert adaptive.quote_warning(bad, passages).startswith("quoted text not found in the cited passages:")
    assert adaptive.quote_warning('It is a "short quote" [a].', passages) is None  # under four words


# -- through QueryService.ask -----------------------------------------------------------------------------------


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(**kw):
        return QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=8, settings=Settings(unified_engine_enabled=True, data_dir=tmp_path / "data", **kw))

    return gw, svc


def test_flag_default_off():
    assert Settings().adaptive_thinking_enabled is False
    assert ADAPTIVE_QUOTE_NOTE not in SYSTEM_PROMPT


def test_flag_off_leaves_think_and_prompt_unchanged(fx):
    gw, svc = fx
    r = svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert gw.generate_calls and all(c["think"] is True for c in gw.generate_calls)
    assert ADAPTIVE_QUOTE_NOTE not in prompt(gw) and "thinking" not in (r.unified or {})
    assert not any("quoted text" in w for w in r.validation_warnings)


def test_flag_on_eligible_question_generates_with_thinking_off(fx):
    gw, svc = fx
    r = svc(adaptive_thinking_enabled=True).ask(ASHWORTH, mode=QueryMode.FAST)
    t = r.unified["thinking"]
    assert t == {"eligible": True, "reasons": [], "think": False}, t
    assert gw.generate_calls and all(c["think"] is False for c in gw.generate_calls)
    assert any(ADAPTIVE_QUOTE_NOTE in c["system"] for c in gw.generate_calls)


def test_flag_on_eligible_forced_through_the_decision(fx, monkeypatch):
    gw, svc = fx
    monkeypatch.setattr(adaptive, "thinking_decision", lambda *a, **k: adaptive.Decision(True, []))
    r = svc(adaptive_thinking_enabled=True).ask(ASHWORTH, mode=QueryMode.FAST)
    assert r.unified["thinking"] == {"eligible": True, "reasons": [], "think": False}
    assert gw.generate_calls and all(c["think"] is False for c in gw.generate_calls)
    # the override never leaks into the next question
    assert adaptive.THINK_OVERRIDE.get() is None


def test_flag_on_ineligible_question_keeps_the_configured_think(fx):
    gw, svc = fx
    r = svc(adaptive_thinking_enabled=True).ask(ASHWORTH + " Unless otherwise agreed?", mode=QueryMode.FAST)
    t = r.unified["thinking"]
    assert not t["eligible"] and t["think"] is True and t["reasons"]
    assert all(c["think"] is True for c in gw.generate_calls)
    r2 = svc(adaptive_thinking_enabled=True, answer_think=False).ask(ASHWORTH + " Unless otherwise agreed?",
                                                                   mode=QueryMode.FAST)
    assert r2.unified["thinking"]["think"] is False


def test_quote_warning_only_with_the_flag(fx):
    gw, svc = fx
    gw.canned_response = None
    for flag in (False, True):
        gw.generate_calls.clear()
        r = svc(adaptive_thinking_enabled=flag).ask(ASHWORTH, mode=QueryMode.FAST)
        assert not any("quoted text" in w for w in r.validation_warnings)


# -- a hand-selected single-document scope counts as the one resolved document ----------------------------------

SCOPED_OK = "Which law governs the agreement?"


@pytest.fixture
def sx(migrated_sqlite_engine, tmp_path):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    sf = get_session_factory(migrated_sqlite_engine)

    def scope(*version_ids):
        ids = []
        with migrated_sqlite_engine.connect() as c:
            for v in version_ids:
                src, path = c.execute(text("SELECT source_id, file_path FROM evidence_versions WHERE id=:v"),
                                      {"v": v}).one()
                ids.append(document_id_for(src, path))
        return QueryScope.for_documents(ids)

    def ask(q, scope=None, **kw):
        gw.generate_calls.clear()
        svc = QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                           top_k=8, settings=Settings(unified_engine_enabled=True, adaptive_thinking_enabled=True,
                                                      data_dir=tmp_path / "data", **kw))
        return svc.ask(q, mode=QueryMode.FAST, scope=scope)

    return gw, scope, ask


def test_scoped_single_document_eligible_wording_thinks_off(sx):
    gw, scope, ask = sx
    r = ask(SCOPED_OK, scope("ev_p"))
    assert r.unified["thinking"] == {"eligible": True, "reasons": [], "think": False}, r.unified["thinking"]
    assert gw.generate_calls and all(c["think"] is False for c in gw.generate_calls)


def test_scoped_single_document_ineligible_wording_thinks(sx):
    gw, scope, ask = sx
    r = ask("Which law governs the agreement unless otherwise agreed?", scope("ev_p"))
    t = r.unified["thinking"]
    assert not t["eligible"] and t["think"] is True and any(x.startswith("condition") for x in t["reasons"])
    assert all(c["think"] is True for c in gw.generate_calls)


def test_scope_of_two_documents_thinks(sx):
    gw, scope, ask = sx
    r = ask(SCOPED_OK, scope("ev_h1", "ev_h2"))
    t = r.unified["thinking"]
    assert not t["eligible"] and t["think"] is True, t
    assert all(c["think"] is True for c in gw.generate_calls)


def test_no_scope_and_no_resolved_document_thinks(sx):
    gw, _, ask = sx
    r = ask(SCOPED_OK)
    t = r.unified["thinking"]
    assert not t["eligible"] and "documents:0" in t["reasons"] and t["think"] is True
    assert all(c["think"] is True for c in gw.generate_calls)


def test_scoped_question_naming_another_document_thinks(sx):
    gw, scope, ask = sx
    r = ask("Under the Master License Agreement with Hazelnut Systems, which law governs?", scope("ev_p"))
    t = r.unified["thinking"]
    assert not t["eligible"] and t["think"] is True, t
    assert all(c["think"] is True for c in gw.generate_calls)


def test_scoped_route_and_passages_are_still_required(sx, monkeypatch):
    gw, scope, ask = sx
    seen = {}
    real = adaptive.thinking_decision

    def spy(q, **kw):
        seen.update(kw)
        return real(q, **kw)

    monkeypatch.setattr(adaptive, "thinking_decision", spy)
    ask(SCOPED_OK, scope("ev_p"))
    assert seen["n_documents"] == 1 and seen["n_passages"] >= 1 and seen["route"] in ("text", "identity")
    # the decision function itself still refuses another route, and no passages
    assert "route:structured" in real(SCOPED_OK, route="structured", n_documents=1, n_passages=2, has_history=False).reasons
    assert "no_passages" in real(SCOPED_OK, route="text", n_documents=1, n_passages=0, has_history=False).reasons
