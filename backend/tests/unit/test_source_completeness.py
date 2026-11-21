"""M-B2: source completeness. A question that explicitly names several files must never be answered from an
available subset while implying every named file was considered.

Real `QueryService` (fast path and, with a recording fake agent, the agent path) over the synthetic library of
`_doc_identity_library` (scratch SQLite + FTS5 + LanceDB; only generation is fake). Run with all three experimental
routing flags at their defaults (off) and with `doc_identity_routing=on`."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.infra.inference.gateway import FakeInferenceGateway
from docket.infra.retrieval.resolver import EvidenceResolver
from docket.services.query.classifier import QueryMode
from docket.services.query.scope import QueryScope
from docket.services.query.service import QueryService
from docket.services.query.trust import AbstentionReason

from _doc_identity_library import Spy, build_library

REVOKED = "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt"          # source REVOKED; an ACTIVE twin exists
SUPERSEDED = "ROWAN_01_01_2011-EX-10-DISTRIBUTION AGREEMENT.txt"       # version SUPERSEDED, no eligible copy
AVAILABLE = "VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt"
OTHER_AVAILABLE = "TAMARIND_07_01_2016-EX-6-SERVICES AGREEMENT.txt"    # /lib
IN_SUB = "HAZELNUT_01_10_2020-EX-1-SERVICES AGREEMENT.txt"             # /lib/sub
NOT_READY = "YARROW_07_03_2016-EX-8-SERVICES AGREEMENT.txt"            # made PENDING by the `pending` fixture
MISSING = "NEVERINGESTED_01_01_2020-EX-1-LEASE AGREEMENT.txt"
UNAVAILABLE_MSG_PREFIX = "A file you named is not available to search"
FLAGS = ("off", "on")


def cmp(a, b):
    return f'Compare "{a}" with "{b}".'


class RecordingAgent:
    def __init__(self):
        self.calls = 0

    def invoke(self, state, config=None):
        from langchain_core.messages import AIMessage

        self.calls += 1
        return {"messages": [AIMessage(content="agent answer")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    spy = Spy(monkeypatch)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(flag="off", agent=None, **kw):
        s = QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                         top_k=8, settings=Settings(doc_identity_routing=flag, **kw), agent=agent)
        return s

    def pending(version_id="ev_s3"):
        with migrated_sqlite_engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET status='PENDING' WHERE id=:i"), {"i": version_id})

    return SimpleNamespace(engine=migrated_sqlite_engine, gw=gw, spy=spy, svc=svc, pending=pending)


def ask(svc, q, scope=None, mode=QueryMode.FAST):
    return svc.ask(q, mode=mode, scope=scope)


def searched(fx, r):
    """The question was processed normally: retrieval ran and it was not refused as source-unavailable."""
    return bool(fx.spy.calls) and r.abstention_reason != AbstentionReason.SOURCE_UNAVAILABLE.value


def assert_refused(fx, r):
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert r.answer.startswith(UNAVAILABLE_MSG_PREFIX)
    assert r.citations == []
    assert fx.spy.calls == [] and fx.gw.generate_calls == []        # nothing searched, no model call


# ---- the known xfail, now a requirement: one available + one unavailable named file ---------------------------

@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("unavailable", [REVOKED, SUPERSEDED])
def test_one_available_one_unavailable_named_file_is_refused(fx, flag, unavailable):
    assert_refused(fx, ask(fx.svc(flag), cmp(unavailable, AVAILABLE)))


@pytest.mark.parametrize("flag", FLAGS)
def test_order_of_names_does_not_matter(fx, flag):
    assert_refused(fx, ask(fx.svc(flag), cmp(AVAILABLE, REVOKED)))


@pytest.mark.parametrize("flag", FLAGS)
def test_not_ready_named_file_is_refused(fx, flag):
    fx.pending()
    assert_refused(fx, ask(fx.svc(flag), cmp(NOT_READY, AVAILABLE)))


@pytest.mark.parametrize("flag", FLAGS)
def test_single_unavailable_named_file_is_refused_not_answered_from_others(fx, flag):
    for name in (REVOKED, SUPERSEDED):
        fx.spy.calls.clear()
        assert_refused(fx, ask(fx.svc(flag), f'What does "{name}" say about termination?'))


@pytest.mark.parametrize("flag", FLAGS)
def test_byte_identical_twin_never_substitutes_for_a_revoked_file(fx, flag):
    # QUINCE_COPY (ACTIVE) has the same bytes as the revoked QUINCE file; the answer must not come from it.
    r = ask(fx.svc(flag), f'What does "{REVOKED}" say about governing law?')
    assert_refused(fx, r)
    assert "zqquince" not in (fx.gw.generate_calls[-1]["prompt"] if fx.gw.generate_calls else "")


@pytest.mark.parametrize("flag", FLAGS)
def test_named_file_unknown_to_the_library_next_to_an_available_one_is_refused(fx, flag):
    assert_refused(fx, ask(fx.svc(flag), cmp(MISSING, AVAILABLE)))


# ---- no leak: the refusal never names a file and is identical for every unavailable reason ------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_refusal_text_is_neutral_and_identical_for_every_reason(fx, flag):
    fx.pending()
    scoped = QueryScope.for_folder("/lib/sub")
    answers = []
    for q, scope in [(cmp(REVOKED, AVAILABLE), None), (cmp(SUPERSEDED, AVAILABLE), None), (cmp(NOT_READY, AVAILABLE), None),
                     (cmp(MISSING, AVAILABLE), None), (cmp(OTHER_AVAILABLE, IN_SUB), scoped)]:
        r = ask(fx.svc(flag), q, scope=scope)
        assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value, q
        assert r.scoped_to is None
        for secret in ("QUINCE", "ROWAN", "YARROW", "NEVERINGESTED", "TAMARIND", "VETCH", "HAZELNUT", ".txt", "revoked"):
            assert secret.lower() not in r.answer.lower(), (secret, q)
        answers.append(r.answer)
    assert len(set(answers)) == 1


# ---- authorization: a mention never widens, mixed inside/outside the selected scope is refused -------------

@pytest.mark.parametrize("flag", FLAGS)
def test_named_file_outside_scope_next_to_one_inside_is_refused(fx, flag):
    r = ask(fx.svc(flag), cmp(OTHER_AVAILABLE, IN_SUB), scope=QueryScope.for_folder("/lib/sub"))
    assert_refused(fx, r)


@pytest.mark.parametrize("flag", FLAGS)
def test_single_outside_scope_keeps_the_existing_message_and_reason(fx, flag):
    r = ask(fx.svc(flag), f'In "{OTHER_AVAILABLE}" who are the parties?', scope=QueryScope.for_folder("/lib/sub"))
    assert r.abstained and "outside the selected folder" in r.answer
    assert r.abstention_reason == AbstentionReason.NO_EVIDENCE.value
    assert fx.spy.calls == []


@pytest.mark.parametrize("flag", FLAGS)
def test_explicit_scope_is_never_widened_by_a_mention(fx, flag):
    r = ask(fx.svc(flag), f'In "{AVAILABLE}" what is the governing law?', scope=QueryScope.for_folder("/lib/sub"))
    assert r.abstained                                   # the named file is outside; nothing was searched
    assert fx.spy.calls == []


# ---- unchanged behaviour ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_two_available_named_files_are_not_refused_and_scope_is_unchanged(fx, flag):
    r = ask(fx.svc(flag), cmp(AVAILABLE, OTHER_AVAILABLE))
    assert searched(fx, r)
    assert fx.spy.scopes()[0] is None                    # no scoping when several files are named (pre-existing)


@pytest.mark.parametrize("flag", FLAGS)
def test_single_available_named_file_still_scopes(fx, flag):
    r = ask(fx.svc(flag), f'In "{AVAILABLE}" what is the governing law?')
    assert searched(fx, r) and fx.spy.scopes() == [["ev_s2"]] and r.scoped_to == [AVAILABLE]


@pytest.mark.parametrize("flag", FLAGS)
def test_title_words_alone_are_not_a_file_reference(fx, flag):
    # "Distribution Agreement" is the title of the revoked/superseded files; plain words must never trigger a refusal.
    r = ask(fx.svc(flag), "What does the Distribution Agreement say about governing law?")
    assert searched(fx, r)


@pytest.mark.parametrize("flag", FLAGS)
def test_a_name_held_by_an_eligible_version_is_available_even_if_an_older_version_is_not(fx, flag):
    # GARNET: superseded predecessor and its current version share one file name.
    r = ask(fx.svc(flag), cmp("GARNET_01_02_2013-EX-11-LICENSE AGREEMENT.txt", AVAILABLE))
    assert searched(fx, r)


# ---- agent path -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_refuses_without_running_the_agent(fx, flag):
    agent = RecordingAgent()
    for q, scope in [(cmp(REVOKED, AVAILABLE), None), (cmp(SUPERSEDED, AVAILABLE), None), (cmp(MISSING, AVAILABLE), None),
                     (cmp(OTHER_AVAILABLE, IN_SUB), QueryScope.for_folder("/lib/sub"))]:
        r = ask(fx.svc(flag, agent=agent), q, scope=scope, mode=QueryMode.AGENT)
        assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value, q
        assert r.answer.startswith(UNAVAILABLE_MSG_PREFIX)
    assert agent.calls == 0 and fx.gw.generate_calls == []


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_unchanged_when_all_named_files_are_available(fx, flag):
    agent = RecordingAgent()
    r = ask(fx.svc(flag, agent=agent), f'In "{AVAILABLE}" what is the governing law?', mode=QueryMode.AGENT)
    assert agent.calls == 1 and r.scoped_to == [AVAILABLE]


# ---- follow-up: a file named earlier in the conversation is still a named source ------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_follow_up_that_carries_an_unavailable_file_from_the_conversation_is_refused(fx, flag):
    from docket.services.query.conversation import ConversationTurn

    fx.gw.canned_response = f'What does "{REVOKED}" say about termination?'     # the standalone rewrite of the follow-up
    r = fx.svc(flag).ask("And what about termination?", mode=QueryMode.FAST, history=[
        ConversationTurn(question=f'Who are the parties in "{REVOKED}"?', answer="Quince Co. and Rowan.")])
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert fx.spy.calls == []

# ---- documented limitation --------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="a lone quoted file name that matches no file the library has ever held is answered "
                   "from the rest of the library (no record exists to prove it was meant as a source); documented in mb2_report")
def test_lone_unknown_file_name_is_not_answered_from_other_files(fx):
    r = ask(fx.svc("off"), f'What does "{MISSING}" say about termination?')
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value


# ---- pure matcher (punctuation-safe, longest name wins, eligible name beats an ineligible predecessor) ------------

def test_find_named_sources_is_punctuation_safe_and_classifies():
    from docket.services.query.signals import find_named_sources

    gone = "ACME,INC_01_01_2020-(D)-SUPPLY AGREEMENT (1).txt"
    here = "BETA_02_02_2021-EX-1-LICENSE AGREEMENT.txt"
    ns = find_named_sources(f"Compare {gone} with {here}.", [here], [gone])
    assert ns.unavailable == (gone.lower(),) and ns.available == (here.lower(),) and ns.unknown == ()


def test_find_named_sources_longest_name_wins_and_current_version_name_is_available():
    from docket.services.query.signals import find_named_sources

    short, longer = "ACME_01_01_2020-EX-1-SUPPLY AGREEMENT.txt", "ACME_01_01_2020-EX-1-SUPPLY AGREEMENT(1).txt"
    ns = find_named_sources(f'What is in "{longer}"?', [short], [longer])
    assert ns.unavailable == (longer.lower(),) and ns.available == ()           # the short name sits inside the longer one
    ns = find_named_sources(f'What is in "{short}"?', [short], [short])         # an old version shares the current name
    assert ns.available == (short.lower(),) and ns.unavailable == ()
