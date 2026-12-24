"""Document identity, `documents.list` and the DOCUMENTS query scope.

Real `QueryService` over a scratch SQLite + FTS5 + LanceDB library with fake generation only (no Ollama)."""
from __future__ import annotations

import io
import json
import re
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
from docket.interfaces.worker import FEATURES, INVALID_PARAMS, build_methods, serve
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope, ScopeKind, empty_scope_message, resolve
from docket.intelligence.query.service import QueryService
from docket.intelligence.query.trust import AbstentionReason
from docket.knowledge.sources.documents import document_id_for, list_documents

from _doc_identity_library import Spy
from test_hybrid_retrieval import _insert_metadata

UNAVAILABLE = "One or more of the selected documents are not available. Remove them or choose again."
LABEL = re.compile(r"^\[[^\]\n]+ #[^\]\n]+\]$", re.M)


class CitingGateway(FakeInferenceGateway):
    """Answers by citing the first label of the context block (valid citations, no model)."""

    def generate(self, *, system, prompt, **opts):
        super().generate(system=system, prompt=prompt, **opts)
        labels = LABEL.findall(prompt)
        return "The answer is stated here " + " ".join(labels[:1]) + "." if labels else "none"


@pytest.fixture
def lib(migrated_sqlite_engine, tmp_path, monkeypatch):
    engine = migrated_sqlite_engine
    gw = CitingGateway()
    sf = get_session_factory(engine)
    writer = LanceIndexWriter(tmp_path / "lancedb")
    holder = SimpleNamespace(table=None)
    spy = Spy(monkeypatch)

    def add(name, vid, sid, root, chunks, *, sub="", sstatus="ACTIVE", vstatus="READY", reason=None, mtime="2026-01-01 00:00:00"):
        recs = [ChunkRecord(chunk_id=f"{vid}_{i}", source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}_{i}",
                            chunk_recipe_id="rcp_1", ordinal=i, heading=None, text=t, content_hash=f"h_{vid}_{i}")
                for i, t in enumerate(chunks)]
        _insert_metadata(engine, recs, status=SourceStatus[sstatus], version_status=VersionStatus[vstatus])
        path = f"{root}/{sub}/{name}" if sub else f"{root}/{name}"
        with engine.begin() as c:
            c.execute(text("UPDATE sources SET path=:p WHERE id=:s"), {"p": root, "s": sid})
            c.execute(text("UPDATE evidence_versions SET file_path=:p, failure_reason=:r, observed_at=:m WHERE id=:i"),
                      {"p": path, "r": reason, "m": mtime, "i": vid})
        FtsIndexWriter(engine).upsert(recs, embeddings=None)
        writer.upsert(recs, embeddings=[gw.embed(r.text) for r in recs])
        holder.table = writer._open_table()
        return document_id_for(sid, path)

    def svc(top_k=8, **kw):
        return QueryService(engine=engine, table=holder.table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=top_k, settings=Settings(**kw))

    return SimpleNamespace(holder=holder, engine=engine, sf=sf, gw=gw, spy=spy, add=add, svc=svc)


def three(lib):
    a = lib.add("a.txt", "ev_a", "src_a", "/lib", ["Alpha agreement. Termination notice is thirty days. zqalpha"])
    b = lib.add("b.txt", "ev_b", "src_a", "/lib", ["Beta agreement. Termination notice is sixty days. zqbeta"])
    c = lib.add("c.txt", "ev_c", "src_a", "/lib", ["Gamma agreement. Termination notice is ninety days. zqgamma"])
    return a, b, c


def ask(lib, ids, q="What is the termination notice?", mode=QueryMode.FAST, **kw):
    return lib.svc(**kw.pop("svc", {})).ask(q, mode=mode, scope=QueryScope.for_documents(ids), **kw)


def prompt(lib):
    return lib.gw.generate_calls[-1]["prompt"]


# ---- identity ------------------------------------------------------------------------------------------------

def test_document_id_is_deterministic_and_shaped():
    i = document_id_for("src_1", "/a/b.txt")
    assert i == document_id_for("src_1", "/a/./b.txt") and re.fullmatch(r"doc_[0-9a-f]{32}", i)
    assert i != document_id_for("src_2", "/a/b.txt") != document_id_for("src_1", "/a/c.txt")


def test_same_filename_in_two_sources_two_ids_and_scope_isolated(lib):
    d1 = lib.add("same.txt", "ev_1", "src_x", "/data/x", ["Marker zqxray fish."], sub="inv")
    d2 = lib.add("same.txt", "ev_2", "src_y", "/data/y", ["Marker zqyank fish."])
    assert d1 != d2
    docs = list_documents(lib.sf)["documents"]
    assert {(d["name"], d["relative_dir"], d["document_id"]) for d in docs} == {("same.txt", "inv", d1), ("same.txt", "", d2)}
    assert len({d["source_name"] for d in docs}) == 2
    r = ask(lib, [d1], "fish marker")
    assert not r.abstained
    assert {c.chunk_id for c in r.citations} <= {"ev_1_0"} and r.citations
    assert "zqyank" not in prompt(lib) and "zqxray" in prompt(lib)
    assert all(set(s) <= {"ev_1"} for s in lib.spy.scopes())


def test_two_of_three_limits_retrieval_prompt_and_citations(lib):
    a, b, c = three(lib)
    r = ask(lib, [a, c])
    assert not r.abstained and r.citations
    p = prompt(lib)
    assert "zqalpha" in p and "zqgamma" in p and "zqbeta" not in p
    assert all(set(s) <= {"ev_a", "ev_c"} for s in lib.spy.scopes()), lib.spy.scopes()
    assert {c_.chunk_id for c_ in r.citations} <= {"ev_a_0", "ev_c_0"}
    assert r.scope_label == "2 selected documents" and r.scope_file_count == 2


def test_agent_path_is_bounded_by_the_selection(lib):
    from langchain_core.messages import AIMessage

    from docket.intelligence.agent.run_context import current_search_scope

    a, b, c = three(lib)
    seen = []

    class Agent:
        def invoke(self, state, config=None):
            seen.append(current_search_scope())
            return {"messages": [AIMessage(content="x")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}

    svc = QueryService(engine=lib.engine, table=lib.holder.table, gateway=lib.gw, resolver=EvidenceResolver(lib.sf), top_k=4,
                       settings=Settings(), agent=Agent())
    svc.ask("q", mode=QueryMode.AGENT, scope=QueryScope.for_documents([a, b]))
    assert seen and set(seen[0]) == {"ev_a", "ev_b"}


# ---- unavailable ---------------------------------------------------------------------------------------------

def assert_unavailable(lib, r):
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert r.answer == UNAVAILABLE and r.citations == []
    assert lib.spy.calls == [] and lib.gw.generate_calls == []


def test_revoked_source_document_is_refused_without_a_model_call(lib):
    a, *_ = three(lib)
    r_doc = lib.add("r.txt", "ev_r", "src_r", "/lib/r", ["Revoked zqrev."], sstatus="REVOKED")
    assert_unavailable(lib, ask(lib, [r_doc]))
    assert_unavailable(lib, ask(lib, [a, r_doc]))          # one bad id sinks the whole selection, never widened
    res = resolve(lib.engine, QueryScope.for_documents([a, r_doc]))
    assert res.empty and res.file_count == 1 and res.reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert empty_scope_message(res) == UNAVAILABLE


def test_unknown_id_is_unavailable(lib):
    three(lib)
    assert_unavailable(lib, ask(lib, ["doc_" + "0" * 32]))


@pytest.mark.parametrize("vstatus", ["PENDING", "FAILED", "SUPERSEDED"])
def test_non_ready_documents_are_unavailable(lib, vstatus):
    a, *_ = three(lib)
    d = lib.add("n.txt", "ev_n", "src_a", "/lib", ["Not ready zqnot."], vstatus=vstatus)
    if vstatus == "SUPERSEDED":
        assert resolve(lib.engine, QueryScope.for_documents([d])).empty
    else:
        assert_unavailable(lib, ask(lib, [a, d]))


def test_duplicate_ids_are_collapsed(lib):
    a, b, _ = three(lib)
    s = QueryScope.for_documents([a, a, b, a])
    assert s.documents == (a, b) and s.label == "2 selected documents"
    assert QueryScope.for_documents([a, a]).label == "1 selected document"
    assert resolve(lib.engine, s).file_count == 2


@pytest.mark.parametrize("bad", [[], ["x"] * 0, [1], ["a", 2], "abc", [""], ["d%d" % i for i in range(51)]])
def test_invalid_scope_input_rejected(bad):
    with pytest.raises(ValueError):
        QueryScope.for_documents(bad)


# ---- a changed document keeps its id ---------------------------------------------------------------------------

def test_reingested_content_keeps_the_id_and_runs_on_the_new_version(lib):
    a, b, _ = three(lib)
    with lib.engine.begin() as c:                                   # ev_a is replaced by a new version of the same file
        c.execute(text("UPDATE evidence_versions SET status='SUPERSEDED' WHERE id='ev_a'"))
    new = lib.add("a.txt", "ev_a2", "src_a", "/lib", ["Alpha amended. Termination notice is fourteen days. zqnewalpha"],
                  mtime="2026-02-01 00:00:00")
    assert new == a                                                  # same path => same document id
    docs = {d["document_id"]: d for d in list_documents(lib.sf)["documents"]}
    assert len([d for d in docs.values() if d["name"] == "a.txt"]) == 1
    r = ask(lib, [a])
    assert not r.abstained and "zqnewalpha" in prompt(lib) and "zqalpha" not in prompt(lib)
    assert {c.chunk_id for c in r.citations} <= {"ev_a2_0"}


@pytest.mark.parametrize("vstatus", ["PENDING", "FAILED"])
def test_while_the_new_version_is_not_ready_the_scope_is_unavailable_not_the_old_content(lib, vstatus):
    a, *_ = three(lib)
    with lib.engine.begin() as c:
        c.execute(text("UPDATE evidence_versions SET status='SUPERSEDED' WHERE id='ev_a'"))
    assert lib.add("a.txt", "ev_a2", "src_a", "/lib", ["New content zqnewer."], vstatus=vstatus,
                   mtime="2026-02-01 00:00:00") == a
    assert_unavailable(lib, ask(lib, [a]))


# ---- multi-document completeness (M-B3/M-B4 machinery driven by the selection) --------------------------------

def _crowded(lib):
    a = lib.add("a.txt", "ev_a", "src_a", "/lib",
                [f"Termination notice period termination notice termination. Alpha clause {i} zqalpha" for i in range(4)])
    b = lib.add("b.txt", "ev_b", "src_a", "/lib", ["Beta file about payment schedules. zqbeta"])
    return a, b


def test_every_selected_document_is_represented_even_when_one_outranks_the_other(lib):
    a, b = _crowded(lib)
    plain = lib.svc(top_k=2)._hybrid("termination notice period", None, ["ev_a", "ev_b"])
    assert {rc.chunk_id.rsplit("_", 1)[0] for rc in plain} == {"ev_a"}       # precondition: A crowds B out
    r = ask(lib, [a, b], "termination notice period", svc={"top_k": 2})
    assert not r.abstained
    assert "zqalpha" in prompt(lib) and "zqbeta" in prompt(lib)


def test_no_selection_behaviour_is_unchanged(lib):
    a, b = _crowded(lib)
    lib.svc(top_k=2).ask("termination notice period", mode=QueryMode.FAST)
    assert "zqbeta" not in prompt(lib)                                         # no required groups without a selection
    lib.gw.generate_calls.clear()
    lib.svc(top_k=2).ask("termination notice period", mode=QueryMode.FAST, scope=QueryScope.for_source("src_a"))
    assert "zqbeta" not in prompt(lib)                                         # source scope: unchanged too


def test_more_documents_than_slots_abstains_with_the_budget_message(lib):
    a, b, c = three(lib)
    r = ask(lib, [a, b, c], svc={"top_k": 2})
    assert r.abstained and r.abstention_reason == AbstentionReason.CONTEXT_BUDGET_EXCEEDED.value
    assert lib.gw.generate_calls == []


def test_context_too_small_abstains_per_m_b4(lib):
    a, b, _ = three(lib)
    r = ask(lib, [a, b], svc={"num_ctx": 2200, "answer_token_reserve": 2000})
    assert r.abstained and r.abstention_reason == AbstentionReason.CONTEXT_BUDGET_EXCEEDED.value
    assert lib.gw.generate_calls == []


# ---- documents.list ----------------------------------------------------------------------------------------------

def test_listing_status_mapping_and_shape(lib):
    lib.add("Ready.PDF", "ev_1", "src_a", "/lib", ["a b c"], sub="2024/q1")
    lib.add("proc.txt", "ev_2", "src_a", "/lib", ["x"], vstatus="PENDING")
    lib.add("bad.docx", "ev_3", "src_a", "/lib", ["y"], vstatus="FAILED",
            reason="failed to parse /home/secret/place/bad.docx for source src_a: file is password protected /home/secret/place")
    lib.add("gone.md", "ev_4", "src_r", "/lib/r", ["z"], sstatus="REVOKED")
    lib.add("noext", "ev_5", "src_a", "/lib", ["z"], vstatus="TEXT_READY")
    lib.add("old.txt", "ev_6", "src_a", "/lib", ["z"], vstatus="SUPERSEDED")
    lib.add("deleted.txt", "ev_7", "src_d", "/lib/d", ["z"], sstatus="DELETED")
    lib.add("tomb.txt", "ev_8", "src_t", "/lib/t", ["z"], sstatus="TOMBSTONED")
    out = list_documents(lib.sf)
    by = {d["name"]: d for d in out["documents"]}
    assert set(by) == {"Ready.PDF", "proc.txt", "bad.docx", "gone.md", "noext"} and out["total"] == 5 and not out["has_more"]
    assert [d["name"] for d in out["documents"]] == ["bad.docx", "gone.md", "noext", "proc.txt", "Ready.PDF"]
    assert (by["Ready.PDF"]["status"], by["Ready.PDF"]["file_type"], by["Ready.PDF"]["relative_dir"],
            by["Ready.PDF"]["chunks"]) == ("ready", "pdf", "2024/q1", 1)
    assert by["Ready.PDF"]["indexed_at"] == "2026-01-01T00:00:00Z" and by["Ready.PDF"]["version_status"] == "ready"
    assert by["proc.txt"]["status"] == "processing" and by["proc.txt"]["error"] is None
    assert by["bad.docx"]["status"] == "failed" and "Password-protected" in by["bad.docx"]["error"]
    assert (by["gone.md"]["status"], by["gone.md"]["source_status"]) == ("unavailable", "revoked")
    assert (by["noext"]["file_type"], by["noext"]["status"], by["noext"]["version_status"]) == ("", "ready", "text_ready")
    blob = json.dumps(out)
    for forbidden in ("/lib", "/home", "secret", "ev_", "rcp_", "evidence_version_id", "chunk_id"):
        assert forbidden not in blob, forbidden


def test_failed_error_text_is_scrubbed_of_paths(lib):
    lib.add("e.txt", "ev_e", "src_a", "/lib", ["x"], vstatus="FAILED", reason="boom reading /var/lib/docket/secret/dir/e.txt now")
    err = list_documents(lib.sf)["documents"][0]["error"]
    assert "/var" not in err and "secret" not in err


def test_pagination_total_and_has_more(lib):
    for i in range(5):
        lib.add(f"f{i}.txt", f"ev_p{i}", "src_a", "/lib", ["x"])
    p1 = list_documents(lib.sf, limit=2, offset=0)
    p3 = list_documents(lib.sf, limit=2, offset=4)
    assert (p1["total"], len(p1["documents"]), p1["has_more"]) == (5, 2, True)
    assert (len(p3["documents"]), p3["has_more"]) == (1, False)
    assert [d["name"] for d in p1["documents"]] == ["f0.txt", "f1.txt"]
    assert list_documents(lib.sf, source_id="nope")["total"] == 0


# ---- worker protocol --------------------------------------------------------------------------------------------

class FakeService:
    def __init__(self):
        self.kwargs = None

    def ask(self, question, **kw):
        self.kwargs = kw
        return SimpleNamespace(answer="ok", abstained=True, citations=[], latency_by_phase={})


def rpc(lib, params_list, method="documents.list", service=None):
    service = service or FakeService()
    ctx = SimpleNamespace(settings=SimpleNamespace(gen_model="m", embed_model="e"), session_factory=lib.sf,
                          vector_writer=SimpleNamespace(table="T"), resolver=SimpleNamespace(resolve=lambda c: None),
                          engine=lib.engine)
    methods = build_methods(ctx, lambda c, t: service)
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": p}) for i, p in enumerate(params_list)]
    out = io.StringIO()
    serve(methods, io.StringIO("\n".join(lines) + "\n"), out)
    return [m for m in map(json.loads, out.getvalue().splitlines()) if m.get("method") != "progress"], service


def test_features_advertised():
    assert "documents.v1" in FEATURES and "scope.documents.v1" in FEATURES


def test_worker_documents_list(lib):
    for i in range(3):
        lib.add(f"f{i}.txt", f"ev_w{i}", "src_a", "/lib", ["x"])
    msgs, _ = rpc(lib, [{}, {"limit": 1, "offset": 1}, {"limit": 0}, {"limit": 501}, {"offset": -1}, {"limit": True},
                        {"source_id": 5}, {"source_id": "src_a"}])
    assert msgs[0]["result"]["total"] == 3 and len(msgs[0]["result"]["documents"]) == 3
    assert msgs[1]["result"]["has_more"] is True and msgs[1]["result"]["documents"][0]["name"] == "f1.txt"
    assert [m["error"]["code"] for m in msgs[2:7]] == [INVALID_PARAMS] * 5
    assert msgs[7]["result"]["total"] == 3


def test_worker_query_ask_documents_scope(lib):
    a, b, _ = three(lib)
    msgs, svc = rpc(lib, [{"question": "q", "scope": {"documents": [a, b, a]}}], method="query.ask")
    sc = svc.kwargs["scope"]
    assert sc.kind == ScopeKind.DOCUMENTS and sc.documents == (a, b)
    bad = [{"documents": []}, {"documents": "abc"}, {"documents": [1]}, {"documents": [""]},
           {"documents": [f"doc_{i}" for i in range(51)]}, {"documents": None}]
    msgs, _ = rpc(lib, [{"question": "q", "scope": s} for s in bad], method="query.ask")
    assert [m["error"]["code"] for m in msgs] == [INVALID_PARAMS] * len(bad)


def test_worker_existing_scope_forms_unchanged(lib):
    msgs, svc = rpc(lib, [{"question": "q", "scope": "src_a"}], method="query.ask")
    assert svc.kwargs["scope"].kind == ScopeKind.SOURCE
