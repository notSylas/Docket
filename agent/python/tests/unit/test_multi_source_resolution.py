"""M-B3: complete explicit source-set resolution.

Two problems left by M-B2, both through the real `QueryService` (scratch SQLite + FTS5 + LanceDB, fake generation only):

1. a question naming TWO OR MORE available files must be answered from that set, with every named file represented;
2. a quoted file name no version ever carried must not be answered from unrelated documents (and ordinary quoted
   prose must never be mistaken for a file name).

Run with the routing flags at their defaults (off) and with `doc_identity_routing=on`."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import builder
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.intelligence.query.trust import AbstentionReason

from _doc_identity_library import Spy, build_library
from test_hybrid_retrieval import _insert_metadata

A = "TAMARIND_07_01_2016-EX-6-SERVICES AGREEMENT.txt"        # ev_s1  /lib   marker zqsone
B = "VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt"          # ev_s2  /lib   marker zqstwo
C = "YARROW_07_03_2016-EX-8-SERVICES AGREEMENT.txt"         # ev_s3  /lib   marker zqsthree
H1 = "HAZELNUT_01_10_2020-EX-1-SERVICES AGREEMENT.txt"      # ev_h1  /lib/sub
H2 = "HAZELNUT_02_11_2021-EX-2-LICENSE AGREEMENT.txt"       # ev_h2  /lib/sub
ORION = "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT.txt"        # ev_o
ORION_COPY = "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt"  # ev_o1 byte-identical to ev_o
REVOKED = "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt"
SUPERSEDED = "ROWAN_01_01_2011-EX-10-DISTRIBUTION AGREEMENT.txt"
MISSING = "NEVERINGESTED_01_01_2020-EX-1-LEASE AGREEMENT.txt"
MSG_PREFIX = "A file you named is not available to search"
FLAGS = ("off", "on")
SAME = "DUPNAME_01_01_2020-EX-1-LEASE AGREEMENT.txt"          # one file name in two different sources


def cmp(*names):
    return "Compare " + " with ".join(f'"{n}"' for n in names) + " on termination."


class RecordingAgent:
    def __init__(self):
        self.calls = 0
        self.search_scopes: list = []
        self.scope_ids: list = []

    def invoke(self, state, config=None):
        from langchain_core.messages import AIMessage

        from docket.intelligence.agent.run_context import current_scope_ids, current_search_scope

        self.calls += 1
        self.search_scopes.append(current_search_scope())
        self.scope_ids.append(list(current_scope_ids()))
        return {"messages": [AIMessage(content="agent answer")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    holder = SimpleNamespace(table=build_library(migrated_sqlite_engine, tmp_path, gw))
    spy = Spy(monkeypatch)
    sf = get_session_factory(migrated_sqlite_engine)
    writer = LanceIndexWriter(tmp_path / "lancedb")

    def svc(flag="off", agent=None, top_k=8, **kw):
        return QueryService(engine=migrated_sqlite_engine, table=holder.table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=top_k, settings=Settings(doc_identity_routing=flag, **kw), agent=agent)

    def add_doc(name, vid, sid, folder, chunks, *, content_hash=None, status="ACTIVE"):
        recs = [ChunkRecord(chunk_id=f"{vid}_{i}", source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}_{i}",
                            chunk_recipe_id="rcp_1", ordinal=i, heading=None, text=t, content_hash=f"h_{vid}_{i}")
                for i, t in enumerate(chunks)]
        _insert_metadata(migrated_sqlite_engine, recs, status=SourceStatus[status], version_status=VersionStatus.READY)
        with migrated_sqlite_engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET file_path=:p, content_hash=:h WHERE id=:i"),
                      {"p": f"{folder}/{name}", "h": content_hash or f"H_{vid}", "i": vid})
        FtsIndexWriter(migrated_sqlite_engine).upsert(recs, embeddings=None)
        writer.upsert(recs, embeddings=[gw.embed(r.text) for r in recs])
        holder.table = writer._open_table()
        builder.build_all(sf)

    return SimpleNamespace(engine=migrated_sqlite_engine, gw=gw, spy=spy, svc=svc, add_doc=add_doc)


def ask(svc, q, scope=None, mode=QueryMode.FAST, **kw):
    return svc.ask(q, mode=mode, scope=scope, **kw)


def refused(fx, r):
    return r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value


def assert_refused(fx, r):
    assert refused(fx, r)
    assert r.answer.startswith(MSG_PREFIX) and r.citations == []
    assert fx.spy.calls == [] and fx.gw.generate_calls == []


def assert_processed(fx, r):
    assert fx.spy.calls and not refused(fx, r)


def prompt_text(fx):
    return fx.gw.generate_calls[-1]["prompt"]


# ---- 1. several available named files: one scope, every file represented ---------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_two_available_named_files_scope_to_the_union(fx, flag):
    r = ask(fx.svc(flag), cmp(A, B))
    assert_processed(fx, r)
    assert r.scoped_to == sorted([A, B])
    union = {"ev_s1", "ev_s2"}
    assert all(set(s) <= union for s in fx.spy.scopes()), fx.spy.scopes()      # nothing outside the named set


@pytest.mark.parametrize("flag", FLAGS)
def test_two_available_named_files_are_both_represented_in_the_prompt(fx, flag):
    r = ask(fx.svc(flag, top_k=2), f'Compare "{A}" with "{B}": what is zqstwo?')
    assert_processed(fx, r)
    p = prompt_text(fx)
    assert "Tamarind" in p and "Vetch" in p


def _ranked(ids):
    from docket.knowledge.retrieval.hybrid import RankedChunk

    return [RankedChunk(chunk_id=c, score=1.0 / (i + 1)) for i, c in enumerate(ids)]


def _signals(*groups):
    from docket.intelligence.query.signals import QuerySignals

    return QuerySignals(scope_version_ids=sorted({v for g in groups for v in g}), named_scope=tuple(tuple(g) for g in groups))


def test_coverage_step_injects_the_missing_file_and_evicts_only_unprotected_tail(fx):
    svc = fx.svc("off", top_k=3)
    ranked = _ranked(["ev_s2_0", "ev_s2_1"])                                        # both slots held by VETCH
    out = svc._ensure_named_coverage("services agreement", None, ranked, _signals(("ev_s1",), ("ev_s2",)), None)
    ids = [rc.chunk_id for rc in out]
    assert any(c.startswith("ev_s1_") for c in ids) and any(c.startswith("ev_s2_") for c in ids)
    assert len(ids) <= 3 and all(c.startswith(("ev_s1_", "ev_s2_")) for c in ids)       # never outside the named set


def test_coverage_step_respects_the_selected_boundary_and_never_widens(fx):
    from docket.intelligence.query.scope import ResolvedScope  # noqa: F401

    svc = fx.svc("off", top_k=3)
    boundary = SimpleNamespace(version_ids=["ev_s2"], label="x", file_count=1)
    out = svc._ensure_named_coverage("q", None, _ranked(["ev_s2_0"]), _signals(("ev_s1",), ("ev_s2",)), boundary)
    assert [rc.chunk_id for rc in out] == ["ev_s2_0"]          # one file left inside the boundary: nothing injected


def test_coverage_step_is_a_no_op_without_a_multi_file_scope(fx):
    svc = fx.svc("off", top_k=3)
    ranked = _ranked(["ev_s2_0"])
    assert svc._ensure_named_coverage("q", None, ranked, _signals(("ev_s2",)), None) is ranked
    assert svc._ensure_named_coverage("q", None, ranked, None, None) is ranked


@pytest.mark.parametrize("flag", FLAGS)
def test_three_available_named_files_are_all_represented(fx, flag):
    r = ask(fx.svc(flag, top_k=3), f'Compare "{A}", "{B}" and "{C}": what is zqsthree?')
    assert_processed(fx, r)
    assert r.scoped_to == sorted([A, B, C])
    p = prompt_text(fx)
    assert all(t in p for t in ("Tamarind", "Vetch", "Yarrow"))
    assert all(set(s) <= {"ev_s1", "ev_s2", "ev_s3"} for s in fx.spy.scopes())


@pytest.mark.parametrize("flag", FLAGS)
def test_single_named_file_is_unchanged(fx, flag):
    r = ask(fx.svc(flag), f'In "{B}" what is the governing law?')
    assert_processed(fx, r)
    assert fx.spy.scopes() == [["ev_s2"]] and r.scoped_to == [B]


@pytest.mark.parametrize("flag", FLAGS)
def test_selected_scope_is_intersected_not_widened_for_a_multi_file_question(fx, flag):
    r = ask(fx.svc(flag), cmp(H1, H2), scope=QueryScope.for_folder("/lib/sub"))
    assert_processed(fx, r)
    assert all(set(s) <= {"ev_h1", "ev_h2"} for s in fx.spy.scopes())


@pytest.mark.parametrize("flag", FLAGS)
def test_named_files_in_and_outside_the_selected_scope_are_refused(fx, flag):
    assert_refused(fx, ask(fx.svc(flag), cmp(A, H1), scope=QueryScope.for_folder("/lib/sub")))
    fx.spy.calls.clear()
    assert_refused(fx, ask(fx.svc(flag), cmp(A, B), scope=QueryScope.for_folder("/lib/sub")))


# ---- 2. unavailable / unknown names ------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("bad", [REVOKED, SUPERSEDED, MISSING])
def test_available_plus_unavailable_or_unknown_is_refused(fx, flag, bad):
    assert_refused(fx, ask(fx.svc(flag), cmp(A, bad)))
    fx.spy.calls.clear()
    assert_refused(fx, ask(fx.svc(flag), cmp(A, B, bad)))


@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("q", [
    f'What does "{MISSING}" say about termination?',
    'What does "ACME, INC_01_01_2020-(D)-SUPPLY AGREEMENT (1).pdf" say about termination?',
    "What does 'Q3_2024_Board_Minutes.docx' decide?",
])
def test_lone_unknown_quoted_file_name_is_refused(fx, flag, q):
    assert_refused(fx, ask(fx.svc(flag), q))


@pytest.mark.parametrize("flag", FLAGS)
def test_refusal_names_nothing_for_any_reason(fx, flag):
    texts = set()
    for q in (cmp(A, REVOKED), cmp(A, MISSING), f'What is in "{MISSING}"?', cmp(A, H1)):
        r = ask(fx.svc(flag), q, scope=QueryScope.for_folder("/lib/sub") if H1 in q else None)
        assert refused(fx, r)
        low = r.answer.lower()
        assert not any(s.lower() in low for s in ("QUINCE", "NEVERINGESTED", "TAMARIND", "HAZELNUT", ".txt", "revoked", "outside"))
        texts.add(r.answer)
    assert len(texts) == 1


# ---- 3. ordinary quoted text is never a source ------------------------------------------------------------------

PROSE = [
    'What does the clause "either party may terminate on notice" mean?',
    'Is "Governing law" a usual heading in a "Supply Agreement"?',
    'He wrote "see the termination clause.pdf" in the margin; what is the governing law?',
    'Explain the phrase "notes: draft.txt" in plain words.',
    'What is the "budget.xlsx" convention?',
    "What is the company's governing law?",
    'The term "Services Agreement" appears often. Who are the parties?',
    "Which file or document covers termination?",
]


@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("q", PROSE)
def test_ordinary_quoted_text_does_not_trigger_a_source_refusal(fx, flag, q):
    r = ask(fx.svc(flag), q)
    assert_processed(fx, r)


@pytest.mark.parametrize("q,expect", [
    ("see the clause.pdf", False), ("notes: draft.txt", False), ("Is this a file? maybe.txt", False),
    ("budget 2024.xlsx", True), ("Q3_2024_Board_Minutes.docx", True), ("ACME, INC_01_01_2020 (1).pdf", True),
    ("Services Agreement.txt", True), ("the services agreement.txt", False),
])
def test_looks_like_file_name(q, expect):
    from docket.intelligence.query.signals import looks_like_file_name

    assert looks_like_file_name(q) is expect


def test_one_word_unknown_name_counts_only_next_to_another_named_file():
    from docket.intelligence.query.signals import find_named_sources

    here = "BETA_02_02_2021-EX-1-LICENSE AGREEMENT.txt"
    assert find_named_sources('What is "budget.xlsx"?', [here], []).unknown == ()
    assert find_named_sources(f'Compare "budget.xlsx" with "{here}".', [here], []).unknown == ("budget.xlsx",)


@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("missing", ["NEVERINGESTED_01_01_2020-EX-1.txt", "Never-Ingested-Lease.pdf"])
def test_unquoted_missing_file_next_to_an_available_one_is_refused(fx, flag, missing):
    """RR-ABS-1: `Compare A with <missing file>` typed without quotes must not be answered from A alone."""
    assert_refused(fx, ask(fx.svc(flag), f"What is the termination notice in {A} and {missing}?"))
    fx.spy.calls.clear()
    assert_refused(fx, ask(fx.svc(flag), f"Compare {A} with {B} and {missing}."))


def test_unquoted_missing_file_is_refused_on_the_agent_path_too(fx):
    q = f"What is the termination notice in {A} and Never-Ingested-Lease.pdf?"
    assert_refused(fx, ask(fx.svc("off"), q, mode=QueryMode.AGENT))


@pytest.mark.parametrize("scope", [None, QueryScope.for_folder("/lib")])
def test_unquoted_missing_file_refusal_does_not_depend_on_or_widen_the_scope(fx, scope):
    """The refusal text is the constant neutral one under any selected scope; no file is searched."""
    r = ask(fx.svc("off"), f"Compare {A} with Never-Ingested-Lease.pdf.", scope=scope)
    assert_refused(fx, r)
    assert "NEVER" not in r.answer.upper().replace("NOT AVAILABLE", "")


@pytest.mark.parametrize("q", [
    f"What is the termination notice in {A}, e.g. notes.txt or README.md?",       # no -/_/digit stem: prose
    f"Compare {A} and {B}. Version v2.0 of the process applies.",                  # dotted number, not a file
    f"What does {A} say about invoices sent to billing@example.com?",             # e-mail address
])
def test_filename_like_prose_is_not_refused(fx, q):
    assert_processed(fx, ask(fx.svc("off"), q))


def test_unquoted_name_detection_is_conservative():
    from docket.intelligence.query.signals import find_named_sources

    here = "Service-Contract-Kestrel.pdf"
    two = [here, "Service-Contract-Larch.pdf"]
    assert find_named_sources("What is in Service-Contract-Nettle.pdf?", [here], []).unknown == ()   # alone: unchanged
    assert find_named_sources(f"Compare {here} with Service-Contract-Nettle.pdf.", [here], []).unknown == (
        "service-contract-nettle.pdf",)
    assert find_named_sources(f"Compare {two[0]} and {two[1]}.", two, []).unknown == ()
    assert find_named_sources(f"Summarize {here}, e.g. notes.txt.", [here], []).unknown == ()        # no -/_/digit


# ---- 4. duplicates and identical content ---------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_naming_one_byte_identical_copy_scopes_to_exactly_that_copy(fx, flag):
    assert_processed(fx, ask(fx.svc(flag), f'In "{ORION_COPY}" who are the parties?'))
    assert fx.spy.scopes() == [["ev_o1"]]
    fx.spy.calls.clear()
    assert_processed(fx, ask(fx.svc(flag), f'In "{ORION}" who are the parties?'))
    assert fx.spy.scopes() == [["ev_o"]]


@pytest.mark.parametrize("flag", FLAGS)
def test_naming_both_identical_copies_covers_both(fx, flag):
    r = ask(fx.svc(flag), cmp(ORION, ORION_COPY))
    assert_processed(fx, r)
    assert r.scoped_to == sorted([ORION, ORION_COPY])
    assert all(set(s) <= {"ev_o", "ev_o1"} for s in fx.spy.scopes())


@pytest.mark.parametrize("flag", FLAGS)
def test_twin_of_a_revoked_file_never_substitutes_in_a_multi_file_question(fx, flag):
    assert_refused(fx, ask(fx.svc(flag), cmp(B, REVOKED)))


@pytest.mark.parametrize("flag", FLAGS)
def test_same_name_different_content_in_two_sources_is_ambiguous_unless_the_scope_picks_one(fx, flag):
    fx.add_doc(SAME, "ev_d1", "src_d1", "/dupa", ["LEASE AGREEMENT one. Marker zqdupone."])
    fx.add_doc(SAME, "ev_d2", "src_d2", "/dupb", ["LEASE AGREEMENT two. Marker zqduptwo."])
    q = f'What does "{SAME}" say?'
    assert_refused(fx, ask(fx.svc(flag), q))
    fx.spy.calls.clear()
    r = ask(fx.svc(flag), q, scope=QueryScope.for_folder("/dupb"))
    assert_processed(fx, r)
    assert fx.spy.scopes() == [["ev_d2"]]


@pytest.mark.parametrize("flag", FLAGS)
def test_same_name_byte_identical_content_in_two_sources_is_one_document(fx, flag):
    for vid, sid, folder in (("ev_e1", "src_e1", "/ea"), ("ev_e2", "src_e2", "/eb")):
        fx.add_doc(SAME, vid, sid, folder, ["LEASE AGREEMENT same. Marker zqsame."], content_hash="H_SAME")
    r = ask(fx.svc(flag), f'What does "{SAME}" say?')
    assert_processed(fx, r)
    assert sorted(fx.spy.scopes()[0]) == ["ev_e1", "ev_e2"]


# ---- 5. agent path -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_two_available_files_run_inside_the_union(fx, flag):
    agent = RecordingAgent()
    r = ask(fx.svc(flag, agent=agent), cmp(A, B), mode=QueryMode.AGENT)
    assert agent.calls == 1 and not refused(fx, r)
    assert sorted(agent.scope_ids[0]) == ["ev_s1", "ev_s2"] and sorted(agent.search_scopes[0]) == ["ev_s1", "ev_s2"]
    assert r.scoped_to == sorted([A, B])


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_refuses_exactly_like_the_fast_path(fx, flag):
    agent = RecordingAgent()
    cases = [(cmp(A, REVOKED), None), (cmp(A, MISSING), None), (f'What is in "{MISSING}"?', None),
             (cmp(A, H1), QueryScope.for_folder("/lib/sub"))]
    for q, scope in cases:
        fast = ask(fx.svc(flag), q, scope=scope)
        agent_r = ask(fx.svc(flag, agent=agent), q, scope=scope, mode=QueryMode.AGENT)
        assert refused(fx, fast) and refused(fx, agent_r), q
        assert fast.answer == agent_r.answer
    assert agent.calls == 0


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_prose_quotes_are_not_refused(fx, flag):
    agent = RecordingAgent()
    r = ask(fx.svc(flag, agent=agent), PROSE[0], mode=QueryMode.AGENT)
    assert agent.calls == 1 and not refused(fx, r)


# ---- 6. follow-ups ---------------------------------------------------------------------------------------------------

def _history(*names):
    return [ConversationTurn(question="Compare " + " and ".join(f'"{n}"' for n in names) + ".", answer="They differ.")]


@pytest.mark.parametrize("flag", FLAGS)
def test_follow_up_rewrite_naming_two_available_files_scopes_to_both(fx, flag):
    fx.gw.canned_response = f'Compare "{A}" with "{B}" on termination.'
    r = fx.svc(flag).ask("And on termination?", mode=QueryMode.FAST, history=_history(A, B))
    assert not refused(fx, r)
    assert r.scoped_to == sorted([A, B])


@pytest.mark.parametrize("flag", FLAGS)
def test_follow_up_rewrite_with_unknown_file_is_refused(fx, flag):
    fx.gw.canned_response = f'What does "{MISSING}" say about termination?'
    r = fx.svc(flag).ask("And on termination?", mode=QueryMode.FAST, history=_history(A))
    assert refused(fx, r) and r.answer.startswith(MSG_PREFIX) and r.citations == []
    assert fx.spy.calls == [] and len(fx.gw.generate_calls) == 1       # only the follow-up rewrite itself


@pytest.mark.parametrize("flag", FLAGS)
def test_question_names_win_over_rewrite_names(fx, flag):
    # The question itself names A; the model-written rewrite also drags in B: the scope stays A (never widened).
    fx.gw.canned_response = f'Compare "{A}" with "{B}" on termination.'
    r = fx.svc(flag).ask(f'And in "{A}"?', mode=QueryMode.FAST, history=_history(A, B))
    assert not refused(fx, r)
    assert fx.spy.scopes()[0] == ["ev_s1"] and r.scoped_to == [A]


# ---- 7. flags / isolation --------------------------------------------------------------------------------------------

def test_routing_flags_default_to_off():
    s = Settings()
    assert (s.kag_scoping, s.doc_routing, s.doc_identity_routing) == ("off", "off", "off")


def test_questions_that_cannot_name_a_file_skip_the_ineligible_name_query(fx, monkeypatch):
    from docket.intelligence.query import service as service_module

    monkeypatch.setattr(service_module, "load_ineligible_names", lambda e: pytest.fail("must not be called"))
    r = ask(fx.svc("off"), "What is the governing law of the services contracts?")
    assert_processed(fx, r)
