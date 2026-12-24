"""M-B4: a multi-document answer must never present a partial comparison as complete.

M-B3 made a question that names several available files search inside their union and guaranteed each file a chunk in
the candidate list. What was still open (see `evals/suites/experiments/mb4_report.md`):

* FAST path: the guaranteed chunks sit at the tail of the candidate list, and the token-budget fit drops the tail
  first, so a required file could vanish from the prompt after the coverage step;
* FAST path: a required file with no retrievable evidence (not indexed yet, revoked/superseded mid-query) was silently
  dropped, and the answer was written from the other file(s);
* AGENT path: the evidence is whatever the agent chose to read; nothing checked that each required file was read.

Policy under test: the FINAL answer context (what the model sees) must hold at least one chunk of every required file
(the authorized versions of the files the question itself names, never a twin), or the query abstains with a closed
code and a message that names nothing. Evidence presence is not answer correctness: nothing here judges the answer.

Through the real `QueryService` (scratch SQLite + FTS5 + LanceDB, fake generation); flags off and `doc_identity_routing=on`."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.documents.parsing.tokens import get_token_counter
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import builder
from docket.intelligence.query import service as service_module
from docket.intelligence.query.citations import build_context_block
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.prompts import SYSTEM_PROMPT
from docket.intelligence.query.service import QueryService
from docket.intelligence.query.trust import AbstentionReason

from _doc_identity_library import Spy, build_library
from test_hybrid_retrieval import _insert_metadata

A = "TAMARIND_07_01_2016-EX-6-SERVICES AGREEMENT.txt"        # ev_s1  src_a  marker zqsone
B = "VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt"          # ev_s2  src_a  marker zqstwo
C = "YARROW_07_03_2016-EX-8-SERVICES AGREEMENT.txt"         # ev_s3  src_a  marker zqsthree
H1 = "HAZELNUT_01_10_2020-EX-1-SERVICES AGREEMENT.txt"      # ev_h1  src_b
ORION = "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT.txt"        # ev_o   (byte-identical twin ev_o1, "(1)")
ORION_TWIN = "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt"
REVOKED = "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt"
UNINDEXED = "NOINDEX_01_01_2020-EX-1-LEASE AGREEMENT.txt"
FLAGS = ("off", "on")
NO_COVERAGE_PREFIX = "No comparison was made"
TOO_MANY_PREFIX = "Too many files were named"
CONTEXT_PREFIX = "The context window"
SOURCE_PREFIX = "A file you named is not available to search"
NE = AbstentionReason.NO_EVIDENCE
CB = AbstentionReason.CONTEXT_BUDGET_EXCEEDED


def cmp(*names, tail="on termination"):
    return "Compare " + " with ".join(f'"{n}"' for n in names) + f" {tail}."


class ReadingAgent:
    """A scripted agent: reads the given chunk ids with real `read_evidence` tool messages, then answers."""

    def __init__(self, chunk_ids=(), answer="agent answer"):
        self.chunk_ids, self.answer = list(chunk_ids), answer
        self.calls = 0

    def invoke(self, state, config=None):
        from langchain_core.messages import AIMessage, ToolMessage

        self.calls += 1
        msgs: list = []
        for i, cid in enumerate(self.chunk_ids):
            msgs.append(AIMessage(content="", tool_calls=[{"name": "read_evidence", "args": {"chunk_id": cid}, "id": f"t{i}"}]))
            msgs.append(ToolMessage(content=json.dumps({"chunk_id": cid, "text": "x"}), tool_call_id=f"t{i}"))
        msgs.append(AIMessage(content=self.answer))
        return {"messages": msgs, "iterations": 1, "tool_calls_made": len(self.chunk_ids), "blocked_calls": []}


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    holder = SimpleNamespace(table=build_library(migrated_sqlite_engine, tmp_path, gw))
    spy = Spy(monkeypatch)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(flag="off", agent=None, top_k=8, **kw):
        return QueryService(engine=migrated_sqlite_engine, table=holder.table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=top_k, settings=Settings(doc_identity_routing=flag, **kw), agent=agent)

    def add_unindexed(name, vid, sid="src_a", folder="/lib"):
        """A READY, ACTIVE file whose chunks exist in the database but are in neither index (nothing retrievable)."""
        recs = [ChunkRecord(chunk_id=f"{vid}_0", source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}_0",
                            chunk_recipe_id="rcp_1", ordinal=0, heading=None, text="Lease. zqnoindex", content_hash=f"h_{vid}_0")]
        _insert_metadata(migrated_sqlite_engine, recs, status=SourceStatus.ACTIVE, version_status=VersionStatus.READY)
        with migrated_sqlite_engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET file_path=:p WHERE id=:i"), {"p": f"{folder}/{name}", "i": vid})
        builder.build_all(sf)

    def tight_num_ctx(question, chunk_ids, keep):
        """num_ctx (reserve 0) that fits the fixed prompt plus: keep>=2 files -> the dearest chunk of each of the first
        `keep` files (one chunk per file, any choice fits, but not every chunk); keep==1 -> a single cheapest chunk."""
        ev = EvidenceResolver(sf).resolve_many(chunk_ids)
        counter = get_token_counter()
        fixed = counter.count(SYSTEM_PROMPT) + counter.count(f"Context:\n{build_context_block([])}\n\nQuestion: {question}\n\nAnswer:")
        cost = {c.chunk_id: counter.count(build_context_block([c])) + 1 for c in ev}
        if keep == 1:
            return fixed + min(cost.values()) + 2
        per_file: dict[str, int] = {}
        for c in ev:
            per_file[c.evidence_version_id] = max(per_file.get(c.evidence_version_id, 0), cost[c.chunk_id])
        return fixed + sum(sorted(per_file.values())[:keep]) + 2

    def rank_union_first(service, order):
        """Pin the global scoped result to `order` (best first) so the worst case is deterministic: one file's chunks
        fill every slot, the other file only arrives through the coverage step (at the tail). Scoped single-file
        legs stay real."""
        from docket.knowledge.retrieval.hybrid import RankedChunk

        real = service._hybrid

        def pinned(question, standalone, scope_ids, top_k=None):
            if scope_ids is not None and len(scope_ids) > 1:
                return [RankedChunk(chunk_id=c, score=1.0 / (i + 1)) for i, c in enumerate(order)][: top_k or service._top_k]
            return real(question, standalone, scope_ids, top_k)

        service._hybrid = pinned
        return service

    return SimpleNamespace(engine=migrated_sqlite_engine, sf=sf, gw=gw, spy=spy, svc=svc, add_unindexed=add_unindexed,
                           tight_num_ctx=tight_num_ctx, rank_union_first=rank_union_first)


def ask(svc, q, mode=QueryMode.FAST, **kw):
    return svc.ask(q, mode=mode, **kw)


def last_context(fx):
    """The evidence block of the last prompt the model saw (not the question, which may repeat file names)."""
    return fx.gw.generate_calls[-1]["prompt"].split("\n\nQuestion:")[0]


def assert_complete(fx, r, *tokens):
    """Not abstained for coverage reasons, and every required file's text is in what the model saw."""
    assert r.abstention_reason not in (NE.value, CB.value, AbstentionReason.SOURCE_UNAVAILABLE.value), r.answer
    assert fx.gw.generate_calls, "the model was never called"
    p = last_context(fx)
    assert all(t in p for t in tokens), (tokens, p[:500])


def assert_abstained(fx, r, reason, prefix):
    # a file revoked or superseded after resolution is reported as unavailable, not as missing evidence
    assert r.abstained and r.abstention_reason in (reason.value, "SOURCE_UNAVAILABLE")
    assert (r.answer.startswith(prefix) or r.answer.startswith("A file you named is not available")) and r.citations == []
    assert fx.gw.generate_calls == []                                # no model call: nothing partial was written


# ---- FAST path: the final prompt holds every required file ----------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_two_documents_both_in_the_prompt_under_a_tight_context_budget(fx, flag):
    q = f'Compare "{A}" with "{B}": what is zqsone?'
    ids = ["ev_s1_0", "ev_s1_1", "ev_s2_0", "ev_s2_1"]
    svc = fx.svc(flag, top_k=4, num_ctx=fx.tight_num_ctx(q, ids, keep=2), answer_token_reserve=0)
    fx.rank_union_first(svc, ["ev_s1_0", "ev_s1_1", "ev_s2_0", "ev_s2_1"])        # TAMARIND outranks VETCH everywhere
    r = ask(svc, q)
    assert_complete(fx, r, "TAMARIND", "VETCH")


@pytest.mark.parametrize("flag", FLAGS)
def test_three_documents_all_in_the_prompt_under_a_tight_context_budget(fx, flag):
    q = f'Compare "{A}", "{B}" and "{C}": what is zqsone?'
    ids = ["ev_s1_0", "ev_s1_1", "ev_s2_0", "ev_s2_1", "ev_s3_0", "ev_s3_1"]
    svc = fx.svc(flag, top_k=6, num_ctx=fx.tight_num_ctx(q, ids, keep=3), answer_token_reserve=0)
    fx.rank_union_first(svc, ["ev_s1_0", "ev_s1_1", "ev_s2_0", "ev_s2_1", "ev_s3_0", "ev_s3_1"])
    r = ask(svc, q)
    assert_complete(fx, r, "TAMARIND", "VETCH", "YARROW")


@pytest.mark.parametrize("flag", FLAGS)
def test_context_too_small_for_one_chunk_per_file_abstains_instead_of_dropping_a_file(fx, flag):
    q = f'Compare "{A}", "{B}" and "{C}": what is zqsone?'
    ids = ["ev_s1_0", "ev_s1_1", "ev_s2_0", "ev_s2_1", "ev_s3_0", "ev_s3_1"]
    r = ask(fx.svc(flag, top_k=6, num_ctx=fx.tight_num_ctx(q, ids, keep=1), answer_token_reserve=0), q)
    assert_abstained(fx, r, CB, CONTEXT_PREFIX)


@pytest.mark.parametrize("flag", FLAGS)
def test_more_named_files_than_top_k_abstains_before_any_search(fx, flag):
    r = ask(fx.svc(flag, top_k=2), cmp(A, B, C))
    assert_abstained(fx, r, CB, TOO_MANY_PREFIX)
    assert fx.spy.calls == []
    assert A not in r.answer and B not in r.answer and C not in r.answer           # names nothing


@pytest.mark.parametrize("flag", FLAGS)
def test_exactly_top_k_named_files_is_supported(fx, flag):
    r = ask(fx.svc(flag, top_k=3), cmp(A, B, C))
    assert_complete(fx, r, "TAMARIND", "VETCH", "YARROW")


# ---- FAST path: a required file with nothing retrievable ------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_named_file_without_retrievable_evidence_abstains_not_a_partial_comparison(fx, flag):
    fx.add_unindexed(UNINDEXED, "ev_ni")
    r = ask(fx.svc(flag), cmp(A, UNINDEXED))
    assert_abstained(fx, r, NE, NO_COVERAGE_PREFIX)
    assert UNINDEXED not in r.answer and A not in r.answer


@pytest.mark.parametrize("flag", FLAGS)
def test_required_file_revoked_after_resolution_abstains(fx, flag, monkeypatch):
    svc = fx.svc(flag)
    real = svc._query_signals

    def revoke_after(*a, **k):
        sig = real(*a, **k)
        with fx.engine.begin() as c:
            c.execute(text("UPDATE sources SET status='REVOKED' WHERE id='src_b'"))
        return sig

    monkeypatch.setattr(svc, "_query_signals", revoke_after)
    r = ask(svc, cmp(A, H1))
    assert_abstained(fx, r, NE, NO_COVERAGE_PREFIX)


@pytest.mark.parametrize("flag", FLAGS)
def test_required_file_superseded_after_resolution_abstains(fx, flag, monkeypatch):
    svc = fx.svc(flag)
    real = svc._query_signals

    def supersede_after(*a, **k):
        sig = real(*a, **k)
        with fx.engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET status='SUPERSEDED' WHERE id='ev_s2'"))
        return sig

    monkeypatch.setattr(svc, "_query_signals", supersede_after)
    r = ask(svc, cmp(A, B))
    assert_abstained(fx, r, NE, NO_COVERAGE_PREFIX)


@pytest.mark.parametrize("flag", FLAGS)
def test_a_revoked_named_file_is_still_refused_up_front(fx, flag):
    r = ask(fx.svc(flag), cmp(A, REVOKED))
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert r.answer.startswith(SOURCE_PREFIX) and fx.spy.calls == [] and fx.gw.generate_calls == []


# ---- duplicate-content documents ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_a_byte_identical_twin_is_never_required_or_substituted(fx, flag):
    r = ask(fx.svc(flag), cmp(ORION, A, tail="on governing law"))
    assert_complete(fx, r, "ORION", "TAMARIND")
    union = {"ev_o", "ev_s1"}
    assert all(set(s) <= union for s in fx.spy.scopes()), fx.spy.scopes()           # the "(1)" twin ev_o1 never enters


@pytest.mark.parametrize("flag", FLAGS)
def test_a_named_twin_is_required_in_its_own_right(fx, flag):
    r = ask(fx.svc(flag, top_k=2), cmp(ORION, ORION_TWIN, tail="on governing law"))
    assert r.abstention_reason != SOURCE_PREFIX
    assert {v for s in fx.spy.scopes() for v in s} <= {"ev_o", "ev_o1"}


# ---- AGENT path ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", FLAGS)
def test_agent_that_read_only_one_document_gets_the_other_required_file_added(fx, flag):
    agent = ReadingAgent(["ev_s1_1"])
    r = ask(fx.svc(flag, agent=agent), cmp(A, B), mode=QueryMode.AGENT)
    assert agent.calls == 1
    assert_complete(fx, r, "TAMARIND", "VETCH")                       # the answer is written from both files
    assert all(set(s) <= {"ev_s1", "ev_s2"} for s in fx.spy.scopes()), fx.spy.scopes()


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_that_read_nothing_still_gets_every_required_file(fx, flag):
    r = ask(fx.svc(flag, agent=ReadingAgent([])), cmp(A, B, C), mode=QueryMode.AGENT)
    assert_complete(fx, r, "TAMARIND", "VETCH", "YARROW")


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_that_read_every_required_file_is_left_alone(fx, flag):
    agent = ReadingAgent(["ev_s1_1", "ev_s2_1"], answer="Both are fine [x].")
    ask(fx.svc(flag, agent=agent), cmp(A, B), mode=QueryMode.AGENT)
    assert fx.spy.calls == []                                         # no supplementary retrieval
    assert agent.calls == 1


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_named_file_without_retrievable_evidence_abstains(fx, flag):
    fx.add_unindexed(UNINDEXED, "ev_ni")
    r = ask(fx.svc(flag, agent=ReadingAgent(["ev_s1_1"])), cmp(A, UNINDEXED), mode=QueryMode.AGENT)
    assert r.abstained and r.abstention_reason == NE.value
    assert r.answer.startswith(NO_COVERAGE_PREFIX) and r.citations == []


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_too_many_named_files_abstains_before_the_agent_runs(fx, flag):
    agent = ReadingAgent([])
    r = ask(fx.svc(flag, agent=agent, top_k=2), cmp(A, B, C), mode=QueryMode.AGENT)
    assert agent.calls == 0
    assert r.abstained and r.abstention_reason == CB.value and r.answer.startswith(TOO_MANY_PREFIX)


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_twin_is_not_substituted(fx, flag):
    r = ask(fx.svc(flag, agent=ReadingAgent([])), cmp(ORION, A, tail="on governing law"), mode=QueryMode.AGENT)
    assert_complete(fx, r, "ORION", "TAMARIND")
    assert all(set(s) <= {"ev_o", "ev_s1"} for s in fx.spy.scopes()), fx.spy.scopes()


@pytest.mark.parametrize("flag", FLAGS)
def test_agent_path_a_single_named_file_is_untouched(fx, flag):
    agent = ReadingAgent([])
    ask(fx.svc(flag, agent=agent), f'In "{A}" what is the governing law?', mode=QueryMode.AGENT)
    assert fx.spy.calls == [] and agent.calls == 1


# ---- follow-ups ------------------------------------------------------------------------------------------------------

def _history(*names):
    return [ConversationTurn(question="Compare " + " and ".join(f'"{n}"' for n in names) + ".", answer="They differ.")]


@pytest.mark.parametrize("flag", FLAGS)
def test_follow_up_naming_two_files_keeps_both_in_the_prompt(fx, flag):
    fx.gw.canned_response = f'Compare "{A}" with "{B}": what is zqsone?'
    r = fx.svc(flag, top_k=4).ask("And on termination?", mode=QueryMode.FAST, history=_history(A, B))
    assert not r.abstained or r.abstention_reason not in (NE.value, CB.value)
    p = last_context(fx)
    assert "TAMARIND" in p and "VETCH" in p


@pytest.mark.parametrize("flag", FLAGS)
def test_follow_up_naming_more_files_than_top_k_abstains(fx, flag):
    fx.gw.canned_response = cmp(A, B, C)
    r = fx.svc(flag, top_k=2).ask("And on termination?", mode=QueryMode.FAST, history=_history(A, B))
    assert r.abstained and r.abstention_reason == CB.value
    assert fx.spy.calls == []


# ---- unit: the budget fit never drops a protected chunk; no protection = unchanged ------------------------------------

def _ev(i, n=300):
    from docket.knowledge.retrieval.resolver import ResolvedEvidence

    return ResolvedEvidence(chunk_id=f"c{i}", text="word " * n, source_display_name=f"f{i}.txt", evidence_version_id=f"v{i}",
                            heading=None, citation_label=f"[f{i}.txt #{i}]")


def _budget_svc(num_ctx):
    return QueryService(engine=None, table=None, gateway=FakeInferenceGateway(), resolver=None, top_k=8,
                        settings=Settings(num_ctx=num_ctx, answer_token_reserve=0))


def test_fit_prompt_without_protection_drops_the_tail_exactly_as_before():
    chunks = [_ev(i) for i in range(5)]
    _, _, inc, dropped = _budget_svc(1400)._fit_prompt("q?", None, chunks)
    assert [c.chunk_id for c in inc] == [c.chunk_id for c in chunks[:len(inc)]]
    assert dropped == [c.chunk_id for c in chunks[len(inc):]] and dropped


def test_fit_prompt_with_protection_keeps_the_protected_tail_chunk():
    chunks = [_ev(i) for i in range(5)]
    svc = _budget_svc(1400)
    _, _, plain, _ = svc._fit_prompt("q?", None, chunks)
    assert "c4" not in {c.chunk_id for c in plain}
    _, _, inc, dropped = svc._fit_prompt("q?", None, chunks, protected=frozenset({"c4"}))
    ids = [c.chunk_id for c in inc]
    assert "c4" in ids and ids == sorted(ids) and "c4" not in dropped
    assert len(ids) == len(plain)                                      # same budget, same number of chunks


def test_routing_flags_still_default_to_off():
    s = Settings()
    assert (s.kag_scoping, s.doc_routing, s.doc_identity_routing) == ("off", "off", "off")
    assert hasattr(service_module, "SOURCE_UNAVAILABLE_MESSAGE")
