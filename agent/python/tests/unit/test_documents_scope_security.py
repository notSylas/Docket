"""Security review of the DOCUMENTS query scope: validation, refusal before any work, no widening/narrowing,
version churn between selection and answer, per-source evidence grants, path hygiene and concurrency.

Real `QueryService` over a scratch SQLite + FTS5 + LanceDB library, fake generation only (no Ollama)."""
from __future__ import annotations

import json
import threading

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.knowledge.retrieval.evidence_read import EvidenceReader
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.interfaces.worker import INVALID_PARAMS
from docket.intelligence.query import service as service_module
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import MAX_SCOPE_DOCUMENTS, QueryScope, ScopeKind, resolve
from docket.intelligence.query.service import QueryService
from docket.intelligence.query.trust import AbstentionReason
from docket.knowledge.sources.documents import available_version_ids, document_id_for, list_documents

from test_documents_scope import (  # noqa: F401  (fixtures and helpers shared with the feature tests)
    LABEL, UNAVAILABLE, CitingGateway, ask, lib, prompt, rpc, three,
)

Q = "What is the termination notice?"


class AllCitingGateway(CitingGateway):
    """Cites every label in the context (one per chunk), so each included document is cited."""

    def generate(self, *, system, prompt, **opts):
        from docket.inference.providers.gateway import FakeInferenceGateway

        FakeInferenceGateway.generate(self, system=system, prompt=prompt, **opts)
        labels = LABEL.findall(prompt)
        return "The answer is stated here " + " ".join(labels) + "." if labels else "none"


class TripAgent:
    """An agent that must never run."""

    calls = 0

    def invoke(self, state, config=None):
        TripAgent.calls += 1
        raise AssertionError("agent must not run for an unavailable scope")


def agent_service(lib, agent):
    return QueryService(engine=lib.engine, table=lib.holder.table, gateway=lib.gw, resolver=EvidenceResolver(lib.sf),
                        top_k=4, settings=Settings(), agent=agent)


# ---- (a) validation ----------------------------------------------------------------------------------------------

BAD_IDS = [
    [], None, 5, {"a": 1}, "doc_x", b"doc_x", [None], [1], ["a", 2], [""], ["a\0b"], ["x" * 201], [["a"]],
    [f"doc_{i}" for i in range(MAX_SCOPE_DOCUMENTS + 1)],
    ["doc_x"] * 501,
]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_for_documents_rejects_bad_input_with_value_error(bad):
    with pytest.raises(ValueError):
        QueryScope.for_documents(bad)


def test_for_documents_accepts_the_boundaries_and_collapses_duplicates():
    assert len(QueryScope.for_documents([f"doc_{i}" for i in range(50)]).documents) == 50
    assert QueryScope.for_documents(["x" * 200]).documents == ("x" * 200,)
    s = QueryScope.for_documents(["b", "a", "b", "a"] * 20)
    assert s.documents == ("b", "a") and s.kind == ScopeKind.DOCUMENTS
    # 51 entries that collapse to 50 are fine; 51 distinct are not
    assert len(QueryScope.for_documents([f"d{i}" for i in range(50)] + ["d0"]).documents) == 50


@pytest.mark.parametrize("bad", [b for b in BAD_IDS if not isinstance(b, bytes)])
def test_worker_query_ask_rejects_the_same_inputs(lib, bad):
    msgs, svc = rpc(lib, [{"question": "q", "scope": {"documents": bad}}], method="query.ask")
    assert msgs[0]["error"]["code"] == INVALID_PARAMS and svc.kwargs is None
    assert "doc_x" not in json.dumps(msgs[0]["error"])  # never echoes the value


def test_worker_query_ask_accepts_the_boundaries(lib):
    ids = [f"doc_{i}" for i in range(50)]
    msgs, svc = rpc(lib, [{"question": "q", "scope": {"documents": ids + ids[:3]}}], method="query.ask")
    assert svc.kwargs["scope"].documents == tuple(ids)
    msgs, svc = rpc(lib, [{"question": "q", "scope": {"documents": ["x" * 200]}}], method="query.ask")
    assert svc.kwargs["scope"].documents == ("x" * 200,)


# ---- (b) unavailable ids refuse before any retrieval or model call ----------------------------------------------

def _unavailable_cases(lib):
    a, b, _ = three(lib)
    return {
        "unknown": "doc_" + "f" * 32,
        "revoked": lib.add("r.txt", "ev_r", "src_r", "/lib/r", ["Revoked zqrev."], sstatus="REVOKED"),
        "deleted_source": lib.add("d.txt", "ev_d", "src_d", "/lib/d", ["Deleted zqdel."], sstatus="DELETED"),
        "tombstoned_source": lib.add("t.txt", "ev_t", "src_t", "/lib/t", ["Tomb zqtomb."], sstatus="TOMBSTONED"),
        "pending": lib.add("p.txt", "ev_p", "src_a", "/lib", ["Pending zqpend."], vstatus="PENDING"),
        "failed": lib.add("f.txt", "ev_f", "src_a", "/lib", ["Failed zqfail."], vstatus="FAILED"),
        "superseded_only": lib.add("s.txt", "ev_s", "src_a", "/lib", ["Old zqold."], vstatus="SUPERSEDED"),
        "missing_source_row": document_id_for("src_never_existed", "/lib/ghost.txt"),
    }, a, b


@pytest.mark.parametrize("name", ["unknown", "revoked", "deleted_source", "tombstoned_source", "pending", "failed",
                                  "superseded_only", "missing_source_row"])
@pytest.mark.parametrize("path", ["fast", "agent"])
@pytest.mark.parametrize("alone", [True, False])
def test_unavailable_member_refuses_before_retrieval_or_model(lib, name, path, alone):
    cases, a, b = _unavailable_cases(lib)
    ids = [cases[name]] if alone else [a, cases[name], b]
    TripAgent.calls = 0
    svc = agent_service(lib, TripAgent())
    mode = QueryMode.FAST if path == "fast" else QueryMode.AGENT
    r = svc.ask(Q, mode=mode, scope=QueryScope.for_documents(ids))
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert r.answer == UNAVAILABLE and r.citations == [] and not r.evidence_grants
    assert lib.spy.calls == [] and lib.gw.generate_calls == [] and TripAgent.calls == 0
    res = resolve(lib.engine, QueryScope.for_documents(ids))
    assert res.empty and res.version_ids == () and res.reason == AbstentionReason.SOURCE_UNAVAILABLE.value


# ---- (c) no implicit widening or narrowing ---------------------------------------------------------------------

def test_two_documents_never_return_a_byte_identical_twin_or_a_same_named_file(lib):
    same = "Common agreement. Termination notice is thirty days. zqcommon"
    a = lib.add("a.txt", "ev_a", "src_a", "/lib", [same])
    b = lib.add("b.txt", "ev_b", "src_a", "/lib", ["Other agreement. Termination notice is sixty days. zqcommon"])
    lib.add("a.txt", "ev_twin", "src_b", "/other", [same])                    # byte-identical twin, another source
    lib.add("a.txt", "ev_samename", "src_a", "/lib", [same + " extra"], sub="archive")  # same name, other folder
    lib.add("c.txt", "ev_c", "src_a", "/lib", ["Third agreement. Termination notice is ninety days. zqcommon"])
    for mode in (QueryMode.FAST,):
        r = ask(lib, [a, b], "termination notice zqcommon", mode=mode)
        assert not r.abstained and r.citations
        assert {c.chunk_id for c in r.citations} <= {"ev_a_0", "ev_b_0"}
        assert all(set(s) <= {"ev_a", "ev_b"} for s in lib.spy.scopes()) and lib.spy.calls
        assert all(g.evidence_version_id in {"ev_a", "ev_b"} for g in r.evidence_grants)
        assert "ninety days" not in prompt(lib) and "extra" not in prompt(lib)


def test_the_selection_is_exactly_its_members_in_the_resolved_boundary(lib):
    a, b, c = three(lib)
    res = resolve(lib.engine, QueryScope.for_documents([c, a]))
    assert res.groups == (("ev_c",), ("ev_a",)) and set(res.version_ids) == {"ev_a", "ev_c"} and not res.empty
    assert not res.contains("ev_b")


# ---- (d) version churn between selection and answer ---------------------------------------------------------------

def _reingest(lib, vid_old, vid_new, name, text_, sid="src_a", root="/lib"):
    with lib.engine.begin() as c:
        c.execute(text("UPDATE evidence_versions SET status='SUPERSEDED' WHERE id=:i"), {"i": vid_old})
    return lib.add(name, vid_new, sid, root, [text_], mtime="2026-03-01 00:00:00")


def test_reingest_before_the_ask_answers_from_the_new_version_only(lib):
    a, b, _ = three(lib)
    assert _reingest(lib, "ev_a", "ev_a2", "a.txt", "Alpha amended. Termination notice is fourteen days. zqnewalpha") == a
    r = ask(lib, [a, b])
    assert not r.abstained
    p = prompt(lib)
    assert "zqnewalpha" in p and "zqalpha" not in p
    assert {c.chunk_id for c in r.citations} <= {"ev_a2_0", "ev_b_0"}
    assert {g.evidence_version_id for g in r.evidence_grants} <= {"ev_a2", "ev_b"}


@pytest.mark.parametrize("ids_of", [["a"], ["a", "b"]])
def test_supersede_between_resolve_and_search_leaks_nothing_new_and_cites_nothing_stale(lib, monkeypatch, ids_of):
    a, b, _ = three(lib)
    real_resolve = service_module.resolve_scope
    fired = []

    def racing_resolve(engine, scope):
        out = real_resolve(engine, scope)
        if not fired:
            fired.append(True)
            _reingest(lib, "ev_a", "ev_a2", "a.txt", "Alpha amended. Termination notice is fourteen days. zqnewalpha")
        return out

    monkeypatch.setattr(service_module, "resolve_scope", racing_resolve)
    ids = [{"a": a, "b": b}[k] for k in ids_of]
    r = ask(lib, ids)                                                    # must not raise
    assert fired
    assert all("ev_a2" not in s for s in lib.spy.scopes())              # the new version is outside the boundary
    assert all("zqnewalpha" not in c["prompt"] and "zqalpha" not in c["prompt"] for c in lib.gw.generate_calls)
    cited = {c.chunk_id for c in r.citations}
    assert not cited & {"ev_a_0", "ev_a2_0"}                             # superseded: stale; new: outside boundary
    assert cited <= {"ev_b_0"}
    assert all(g.evidence_version_id == "ev_b" for g in r.evidence_grants)
    if ids_of == ["a"]:
        assert r.abstained and r.citations == []


def test_supersede_between_resolve_and_the_agent_run_keeps_the_boundary(lib, monkeypatch):
    from langchain_core.messages import AIMessage

    from docket.intelligence.agent.run_context import current_search_scope

    a, b, _ = three(lib)
    real_resolve = service_module.resolve_scope
    seen = []

    def racing_resolve(engine, scope):
        out = real_resolve(engine, scope)
        _reingest(lib, "ev_a", "ev_a2", "a.txt", "Alpha amended. zqnewalpha")
        return out

    class Agent:
        def invoke(self, state, config=None):
            seen.append(list(current_search_scope() or []))
            return {"messages": [AIMessage(content="x")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}

    monkeypatch.setattr(service_module, "resolve_scope", racing_resolve)
    r = agent_service(lib, Agent()).ask("q", mode=QueryMode.AGENT, scope=QueryScope.for_documents([a, b]))
    assert seen == [["ev_a", "ev_b"]] or [set(s) for s in seen] == [{"ev_a", "ev_b"}]
    assert not any("ev_a2" in s for s in seen) and not (set(c.chunk_id for c in r.citations) & {"ev_a2_0"})


# ---- (e) multi-document grants are source specific ---------------------------------------------------------------

def test_grants_of_documents_in_two_sources_are_source_specific_and_not_cross_readable(lib):
    gw = AllCitingGateway()
    d1 = lib.add("one.txt", "ev_1", "src_x", "/data/x", ["Shared topic fish. Marker zqxray."])
    d2 = lib.add("two.txt", "ev_2", "src_y", "/data/y", ["Shared topic fish. Marker zqyank."])
    svc = QueryService(engine=lib.engine, table=lib.holder.table, gateway=gw, resolver=EvidenceResolver(lib.sf),
                       top_k=8, settings=Settings())
    r = svc.ask("shared topic fish marker", mode=QueryMode.FAST, scope=QueryScope.for_documents([d1, d2]))
    assert not r.abstained
    by_chunk = {g.chunk_id: g for g in r.evidence_grants}
    assert set(by_chunk) == {"ev_1_0", "ev_2_0"}
    assert (by_chunk["ev_1_0"].source_id, by_chunk["ev_1_0"].evidence_version_id) == ("src_x", "ev_1")
    assert (by_chunk["ev_2_0"].source_id, by_chunk["ev_2_0"].evidence_version_id) == ("src_y", "ev_2")
    reader = EvidenceReader(lib.sf)
    assert reader.read("ev_1_0", ["ev_1"])["outcome"] == "ok"
    assert reader.read("ev_2_0", ["ev_2"])["outcome"] == "ok"
    assert reader.read("ev_1_0", ["ev_2"]) == {"outcome": "not_found"}
    assert reader.read("ev_2_0", ["ev_1"]) == {"outcome": "not_found"}
    assert reader.read("ev_1_0", [by_chunk["ev_2_0"].evidence_version_id]) == {"outcome": "not_found"}


# ---- (f) no private paths in documents.list -------------------------------------------------------------------

HOME = "/home/alice"
ADVERSARIAL = [
    f"failed to parse {HOME}/secret/Reports/bad.docx for source src_a: boom",
    "boom reading /var/lib/docket/secret/dir/e.txt now",
    r"cannot open C:\Users\alice\Documents\secret\bad.docx: access denied",
    r"\\fileserver\share\secret\bad.docx unreachable",
    "file:///home/alice/secret/bad.docx could not be read",
    "~/secret/bad.docx: permission denied",
    "error in ev_adv chunk ev_adv_0 evidence_version_id=ev_adv rcp_1 while reading /lib/secret/adv.txt",
    "Traceback (most recent call last):\n  File \"/home/alice/.venv/lib/python3.12/site-packages/x.py\", line 3\nValueError: /lib/secret/adv.txt",
    "../../../etc/passwd secret traversal",
    "x" * 5000 + " /home/alice/tail-secret",
    "",
]


@pytest.mark.parametrize("reason", ADVERSARIAL)
def test_failed_document_error_text_never_carries_private_paths_or_ids(lib, reason):
    lib.add("adv.txt", "ev_adv", "src_a", "/lib", ["x"], vstatus="FAILED", reason=reason or None, sub="secret")
    out = list_documents(lib.sf)
    blob = json.dumps(out)
    for forbidden in (HOME, "/home", "/var", "/etc", "C:\\", "\\\\fileserver", "file://", "~/", "ev_adv", "rcp_",
                      "Traceback", "site-packages", "tail-secret", "/lib", "src_a: "):
        assert forbidden not in blob, (forbidden, blob[:400])
    d = out["documents"][0]
    assert "/" not in d["error"] and "fileserver" not in d["error"] and "Users" not in d["error"]
    assert d["status"] == "failed" and isinstance(d["error"], str) and d["error"] and len(d["error"]) < 600
    assert d["relative_dir"] == "secret" and "/" not in d["name"]


def test_listing_of_every_document_kind_has_no_paths_or_internal_ids(lib):
    lib.add("ok.pdf", "ev_k1", "src_a", "/home/alice/Documents/lib", ["a"], sub="deep/er")
    lib.add("proc.txt", "ev_k2", "src_a", "/home/alice/Documents/lib", ["a"], vstatus="PENDING")
    lib.add("bad.txt", "ev_k3", "src_a", "/home/alice/Documents/lib", ["a"], vstatus="FAILED", reason=ADVERSARIAL[0])
    lib.add("gone.txt", "ev_k4", "src_r", "/home/alice/Documents/gone", ["a"], sstatus="REVOKED")
    lib.add("tx.txt", "ev_k5", "src_a", "/home/alice/Documents/lib", ["a"], vstatus="TEXT_READY")
    lib.add("same.txt", "ev_k6", "src_s1", "/home/alice/Docs", ["a"])
    lib.add("same.txt", "ev_k7", "src_s2", "/home/alice/work/Docs", ["a"])       # colliding source names
    out = list_documents(lib.sf)
    blob = json.dumps(out)
    assert len(out["documents"]) == 7
    for forbidden in ("/home", "ev_k", "rcp_", "chunk_id", "evidence_version", "/Documents", "Documents/"):
        assert forbidden not in blob, forbidden
    for d in out["documents"]:
        assert set(d) == {"document_id", "name", "file_type", "relative_dir", "source_id", "source_name",
                          "source_status", "status", "version_status", "indexed_at", "error", "chunks"}
        assert not d["relative_dir"].startswith("/") and ".." not in d["relative_dir"].split("/")
        assert not d["source_name"].startswith("/") and "/home" not in d["source_name"]


# ---- (g) concurrency ---------------------------------------------------------------------------------------------

def test_concurrent_asks_on_different_scopes_with_a_reingest_do_not_cross_contaminate(lib):
    a, b, c = three(lib)
    results: dict[str, list] = {"a": [], "b": []}
    errors: list[BaseException] = []
    stop = threading.Event()
    start = threading.Barrier(3)

    def asker(key, doc, own_vid, marker, other_markers):
        gw = CitingGateway()
        svc = QueryService(engine=lib.engine, table=lib.holder.table, gateway=gw, resolver=EvidenceResolver(lib.sf),
                           top_k=8, settings=Settings())
        try:
            start.wait(timeout=30)
            for _ in range(6):
                r = svc.ask(Q, mode=QueryMode.FAST, scope=QueryScope.for_documents([doc]))
                results[key].append((r, [x["prompt"] for x in gw.generate_calls[-1:]], own_vid, marker, other_markers))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def churn():
        try:
            start.wait(timeout=30)
            flip = 0
            while not stop.is_set() and flip < 400:
                flip += 1
                stop.wait(0.005)  # bounded, non-spinning writer
                # an unrelated third document keeps being re-versioned (status flips; no index writes)
                with lib.engine.begin() as conn:
                    conn.execute(text("UPDATE evidence_versions SET status=:s WHERE id='ev_c'"),
                                 {"s": "PENDING" if flip % 2 else "READY"})
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    ta = threading.Thread(target=asker, args=("a", a, "ev_a", "zqalpha", ("zqbeta", "zqgamma")))
    tb = threading.Thread(target=asker, args=("b", b, "ev_b", "zqbeta", ("zqalpha", "zqgamma")))
    tc = threading.Thread(target=churn)
    for t in (ta, tb, tc):
        t.start()
    ta.join(60)
    tb.join(60)
    stop.set()
    tc.join(30)
    assert not errors, errors
    for key in ("a", "b"):
        assert len(results[key]) == 6
        for r, prompts, own, marker, others in results[key]:
            assert not r.abstained and r.citations
            assert {c.chunk_id for c in r.citations} == {f"{own}_0"}
            assert all(g.evidence_version_id == own for g in r.evidence_grants)
            assert all(marker in p and not any(o in p for o in others) for p in prompts)


def test_available_version_ids_matches_resolve_for_each_member(lib):
    a, b, c = three(lib)
    groups, n = available_version_ids(lib.sf, [c, "doc_" + "0" * 32, a])
    assert groups == (("ev_c",), (), ("ev_a",)) and n == 2
