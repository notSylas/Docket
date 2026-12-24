"""WP-1: the opt-in, bounded development diagnostic trace (`docket.intelligence.query.diag_trace`)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from _doc_identity_library import NAME, build_library
from test_identity_first_service import ASHWORTH, _documents

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.intelligence.query import diag_trace
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.diag_trace import DiagTrace
from docket.intelligence.query.service import QueryService


@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    monkeypatch.delenv("DOCKET_DIAG_TRACE", raising=False)
    monkeypatch.delenv("DOCKET_DIAG_EXCERPTS", raising=False)
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(**kw):
        return QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf), top_k=8,
                            settings=Settings(data_dir=tmp_path / "data", **kw))

    return SimpleNamespace(engine=migrated_sqlite_engine, svc=svc, gw=gw)


def frozen(r):
    return (r.answer, [c.model_dump() for c in r.citations], r.abstained, r.validation_warnings, r.mode,
            r.abstention_reason, r.scoped_to, r.answer_checks)


# -- off by default -------------------------------------------------------------------------------------------------


def test_off_by_default_no_collector_and_no_trace(fx):
    assert diag_trace.DiagTrace.create() is None
    r = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    assert r.diagnostic_trace is None
    assert "diagnostic_trace" not in json.dumps({k: v for k, v in r.model_dump().items() if v is not None})


def test_explicit_request_or_env_enables(fx, monkeypatch):
    assert fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, diagnostics=True).diagnostic_trace is not None
    monkeypatch.setenv("DOCKET_DIAG_TRACE", "1")
    assert fx.svc().ask(ASHWORTH, mode=QueryMode.FAST).diagnostic_trace is not None
    monkeypatch.setenv("DOCKET_DIAG_TRACE", "0")
    assert fx.svc().ask(ASHWORTH, mode=QueryMode.FAST).diagnostic_trace is None


def test_tracing_never_changes_the_answer(fx):
    off = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST)
    on = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, diagnostics=True)
    assert frozen(off) == frozen(on)


# -- content ---------------------------------------------------------------------------------------------------------


def test_trace_content_covers_retrieval_selection_citations_and_decision(fx):
    t = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, diagnostics=True).diagnostic_trace
    assert t["schema"] == "docket.diag_trace/1"
    legs = {(leg["leg"]) for leg in t["retrieval"]["legs"]}
    assert {"fts", "vector"} <= legs
    assert all("rank" in i and "chunk_id" in i for leg in t["retrieval"]["legs"] for i in leg["ids"])
    fused = t["retrieval"]["fused"]
    assert fused and all({"rank", "score", "legs", "chunk_id", "version_id", "text_hash"} <= set(f) for f in fused)
    assert any("fts#q0" in f["legs"] or "vector#q0" in f["legs"] for f in fused)
    assert t["evidence_selected"] and t["evidence_selected"][0]["stage"] == "prompt"
    assert t["decision"]["answer_outcome"] in {"complete", "partial", "insufficient_evidence"}
    assert "violation_codes" in t["decision"]
    assert t["authorized_scope"]["unrestricted"] is True
    assert any(s["stage"] == "prompt_fit" for s in t["stages"])


def test_text_only_with_the_second_flag(fx):
    plain = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, diagnostics=True).diagnostic_trace
    assert plain["excerpts_included"] is False
    assert not any("excerpt" in x for x in plain["evidence_selected"] + plain["retrieval"]["fused"])
    assert "Governing law" not in json.dumps(plain)
    rich = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, diagnostics=True, diagnostics_excerpts=True).diagnostic_trace
    assert rich["excerpts_included"] is True
    assert all(len(x["excerpt"]) <= diag_trace.EXCERPT_CHARS for x in rich["evidence_selected"])
    assert any("excerpt" in x for x in rich["evidence_selected"])


def test_token_budget_drops_are_recorded_as_rejections(fx, monkeypatch):
    from docket.intelligence.query import service as sm

    real = sm.QueryService._fit_prompt

    def tight(self, question, history, resolved, protected, **kw):
        system, prompt, kept, dropped = real(self, question, history, resolved, protected, **kw)
        gone = [r.chunk_id for r in kept[1:]]
        return system, prompt, kept[:1], list(dropped) + gone

    monkeypatch.setattr(sm.QueryService, "_fit_prompt", tight)
    t = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, diagnostics=True).diagnostic_trace
    why = {x["reason"] for x in t["evidence_rejected"]}
    assert "dropped_to_fit_token_budget" in why
    assert len(t["evidence_selected"]) == 1


# -- authorization ---------------------------------------------------------------------------------------------------


def test_scope_to_one_document_names_no_other_document(fx):
    scope = _documents(fx, "ev_p")
    t = fx.svc().ask(ASHWORTH, mode=QueryMode.FAST, scope=scope, diagnostics=True).diagnostic_trace
    blob = json.dumps(t)
    assert t["authorized_scope"]["unrestricted"] is False and t["authorized_scope"]["version_ids"] == ["ev_p"]
    for vid, name in NAME.items():
        if vid != "ev_p":
            assert vid not in blob and name not in blob, (vid, name)
    assert all(x["version_id"] == "ev_p" for x in t["retrieval"]["fused"] + t["evidence_selected"])


def test_unauthorized_passage_is_counted_not_named():
    d = DiagTrace()
    d.set_scope(["v_ok"])
    ev_ok = SimpleNamespace(chunk_id="c1", evidence_version_id="v_ok", source_id="s", source_display_name="ok.pdf",
                            heading="H", location="page 2", text="alpha")
    ev_no = SimpleNamespace(chunk_id="c2", evidence_version_id="v_secret", source_id="s", source_display_name="secret.pdf",
                            heading="H", location="page 9", text="classified")
    d.selected("t", [ev_ok, ev_no])
    d.rejected("t", "why", [ev_no])
    d.candidate_documents([("v_ok", "ok.pdf"), ("v_secret", "secret.pdf")], "t")
    d.citation("c2", label="[x]", resolved=True, authorized=False, version_id="v_secret", document="secret.pdf")
    out = d.to_dict()
    blob = json.dumps(out)
    assert "v_secret" not in blob and "secret.pdf" not in blob and "classified" not in blob
    assert out["withheld_unauthorized_count"] == 3
    assert out["evidence_selected"][0]["chunk_id"] == "c1" and out["citations"][0]["authorized"] is False


# -- bounds ----------------------------------------------------------------------------------------------------------


def test_trace_is_bounded():
    d = DiagTrace(excerpts=True)
    d.set_scope(None)
    for i in range(400):
        ev = SimpleNamespace(chunk_id=f"c{i}", evidence_version_id="v", source_id="s", source_display_name="d" * 500,
                             heading="h" * 500, location="l" * 500, text="x" * 5000)
        d.selected("big", [ev])
        d.rejected("big", "r" * 500, [ev])
        d.claim({"kind": "cited_sentence", "blob": "y" * 5000})
        d.retrieval_leg("big", "fts", i % 3, [f"c{j}" for j in range(500)])
    d.table_record({"plan_raw": "p" * 5000, "plan": {"k": ["z" * 5000] * 100}, "operands": [{"v": "o" * 5000}] * 500})
    out = d.to_dict()
    assert len(json.dumps(out, default=str).encode()) <= diag_trace.MAX_BYTES
    assert out["truncated"]
    assert len(out["evidence_selected"]) <= diag_trace.MAX_LIST
    assert all(len(leg["ids"]) <= diag_trace.MAX_LEG_IDS for leg in out["retrieval"]["legs"])
    assert len(out["retrieval"]["legs"]) <= 24


def test_table_record_maps_plan_operands_and_refusal():
    d = DiagTrace()
    d.table_record({"tables_offered": ["t1", "t2"], "plan_raw": '{"operation":"sum"}', "plan": {"operation": "sum", "table": "t2"},
                    "bindings": [{"kind": "period", "value": "2024"}], "refusal": {"code": "unit_mismatch"},
                    "operands": [{"original": "1,200", "chunk_ids": ["c1"]}], "result": {"value": "1200"}}, "limitation")
    out = d.to_dict()
    assert [t["table_id"] for t in out["candidate_tables"]] == ["t1", "t2"]
    assert [t["chosen"] for t in out["candidate_tables"]] == [False, True]
    assert out["plan"]["validated"]["operation"] == "sum" and out["plan"]["refusal"]["code"] == "unit_mismatch"
    assert out["execution"]["status"] == "limitation" and out["execution"]["operands"][0]["original"] == "1,200"
    assert out["bindings"]["table_bindings"][0]["kind"] == "period"


def test_citation_audit_trace_records_claims_and_never_changes_the_record():
    from docket.intelligence.query import citation_audit

    ev = SimpleNamespace(chunk_id="c1", citation_label="[a.pdf #c1]", evidence_version_id="v", text="Net income was 18.4 million.",
                         source_display_name="a.pdf")
    kw = dict(allowed_version_ids={"v"}, question="What was net income?")
    ans = "Net income was 19.9 million. [a.pdf #c1]"
    d = DiagTrace()
    traced = citation_audit.audit(ans, [ev], trace=d, **kw)
    assert traced == citation_audit.audit(ans, [ev], **kw)
    claims = d.to_dict()["claims"]
    sentence = next(c for c in claims if c["kind"] == "cited_sentence")
    assert sentence["attributed"] is False and sentence["figures_missing_from_cited"] == ["19.9"]
    assert {c["code"] for c in claims if c["kind"] == "violation"} == {v["code"] for v in traced["violations"]}
