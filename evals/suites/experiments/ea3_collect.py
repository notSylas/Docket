"""E-A3 collect: ingest the independent scratch library (indexes base, kag and independent repeats base2, kag2),
measure indexing cost, check graph provenance, record fused candidate lists per question and index.

  DOCKET_DATA_DIR=~/docket-ea3/tmp-home python ea3_collect.py ingest --index base|kag|base2|kag2
  DOCKET_DATA_DIR=~/docket-ea3/tmp-home python ea3_collect.py query --out ~/docket-ea3/out/collect.json
Retrieval only. KAG-lite is production code (QueryService._kag_scope) executed unchanged.
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea3_common as C  # noqa: E402
from ea1_rerank import VramSampler  # noqa: E402
from ea2_collect import cand, dir_mb, open_ctx, retrieve, vmhwm_mb  # noqa: E402  (open_ctx/GpuLedger use the re-pointed paths)

BUDGET_S = 3300.0
KAG_INDEXES = ("kag", "kag2")
ALL_INDEXES = ("base", "kag", "base2", "kag2")


def graph_check(index: str, gw) -> dict:
    from sqlalchemy import text

    from docket.eval.scoring import normalize_text

    ctx, _ = open_ctx(index, gw)
    out: dict = {}
    with ctx.engine.connect() as c:
        q = lambda s: c.execute(text(s)).all()  # noqa: E731
        out["documents"] = q("select count(*) from documents")[0][0]
        out["entities"] = q("select count(*) from kag_entities")[0][0]
        out["entity_edges"] = q("select count(*) from kag_document_entities")[0][0]
        out["clause_edges"] = q("select count(*) from kag_document_clauses")[0][0]
        out["orphan_entities"] = q("select count(*) from kag_entities e where not exists (select 1 from kag_document_entities d where d.entity_id=e.id)")[0][0]
        rows = q("select d.chunk_id, d.span_start, d.span_end, d.evidence_kind, doc.evidence_version_id, ch.evidence_version_id, ch.text "
                 "from kag_document_entities d join documents doc on doc.id=d.document_id left join chunks ch on ch.id=d.chunk_id")
        viol = {"edge_chunk_missing": 0, "edge_chunk_other_version": 0, "span_out_of_range": 0, "span_slice_empty": 0}
        kinds: dict = {}
        for cid, s, e, kind, dver, cver, ctext in rows:
            kinds[str(kind)] = kinds.get(str(kind), 0) + 1
            if cid and cver is None:
                viol["edge_chunk_missing"] += 1
            elif cid and cver != dver:
                viol["edge_chunk_other_version"] += 1
            if kind == "span" and ctext is not None:
                if s is None or e is None or not (0 <= s < e <= len(ctext)):
                    viol["span_out_of_range"] += 1
                elif not normalize_text(ctext[s:e]):
                    viol["span_slice_empty"] += 1
        out["entity_edge_kinds"] = kinds
        crow = q("select cl.chunk_id, doc.evidence_version_id, ch.evidence_version_id from kag_document_clauses cl "
                 "join documents doc on doc.id=cl.document_id left join chunks ch on ch.id=cl.chunk_id")
        viol["clause_chunk_missing"] = sum(1 for _, _, cv in crow if cv is None)
        viol["clause_chunk_other_version"] = sum(1 for _, dv, cv in crow if cv is not None and cv != dv)
        out["violations"] = viol
    ctx.engine.dispose()
    return out


def ingest(index: str) -> None:
    from docket.eval.runner import EvalRunner

    gw = C.E1.timed_gateway()
    data = C.WORK3 / "data" / index
    if data.exists():
        shutil.rmtree(data)
    os.environ["DOCKET_KAG_SCOPING"] = "on" if index in KAG_INDEXES else "off"
    t0, c0 = time.time(), os.times()
    with VramSampler() as vs:
        with EvalRunner(C.CORPUS3, gateway=gw, data_dir=data) as r:
            r.ingest()
            fails = list(r.ingest_failures)
            n_chunks = len(r._indexed_text)
    c1 = os.times()
    rec = {
        "index": index, "wall_s": time.time() - t0,
        "cpu_user_s": c1.user - c0.user + c1.children_user - c0.children_user,
        "cpu_sys_s": c1.system - c0.system + c1.children_system - c0.children_system, "embed_s": type(gw).embed_seconds,
        "peak_rss_mb_parent": vmhwm_mb(), "peak_rss_mb_children": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024,
        "vram_peak_gib": vs.peak / 2**30, "vram_base_gib": vs.base / 2**30, "chunks": n_chunks, "failures": fails,
        "sqlite_mb": (data / "docket.sqlite3").stat().st_size / 2**20, "data_dir_mb": dir_mb(data),
    }
    C.GpuLedger.add(f"ingest {index}", type(gw).embed_seconds)
    if index in KAG_INDEXES:
        rec["graph"] = graph_check(index, gw)
    (C.WORK3 / "out").mkdir(exist_ok=True)
    json.dump(rec, open(C.WORK3 / "out" / f"ingest-{index}.json", "w"), indent=1)
    print(json.dumps(rec, indent=1)[:1200])


def run_queries(out_path: str) -> None:
    from sqlalchemy import text

    from docket.infra.retrieval import hybrid as H
    from docket.services.query.service import QueryService

    gw = C.E1.timed_gateway()
    questions = C.questions()
    ctxs = {i: open_ctx(i, gw) for i in ALL_INDEXES}
    ctxs["base"][0].gateway.embed("warm up")
    ver_ok, names = {}, {}
    for i, (ctx, _) in ctxs.items():
        ver_ok[i] = set(H._eligible_version_ids(ctx.engine))
        with ctx.engine.connect() as c:
            names[i] = {r[0]: r[1] for r in c.execute(text("select id, file_path from evidence_versions")).all()}
    res = {"questions": [], "indexes": list(ALL_INDEXES)}
    with VramSampler() as vs:
        for qi, q in enumerate(questions):
            if C.GpuLedger.total() + type(gw).embed_seconds > BUDGET_S:
                sys.exit("GPU budget exhausted")
            rec = {k: q[k] for k in ("id", "type", "category", "style", "phrasing", "question", "gold", "gold_docs", "same_company_docs")}
            rec["arms"] = {}
            for index in ALL_INDEXES:
                ctx, table = ctxs[index]
                ranked, dt = retrieve(ctx, table, gw, q["question"], 30, 30)
                chunks = ctx.resolver.resolve_many([r.chunk_id for r in ranked])
                arm = {"retrieval_s": dt, "cands": [cand(c, i) for i, c in enumerate(chunks)],
                       "authz_violations": sum(1 for c in chunks if c.evidence_version_id not in ver_ok[index])}
                r12, dt12 = retrieve(ctx, table, gw, q["question"], 12, 30)
                arm["prod_s"] = dt12
                rec["arms"][f"{index}:A30"] = arm
                if index in KAG_INDEXES:
                    stub = SimpleNamespace(_engine=ctx.engine, _top_k=12)
                    stub._hybrid = (lambda ctx=ctx, table=table: lambda qq, st, sc, top_k=None: H.hybrid_search(
                        engine=ctx.engine, table=table, gateway=gw, query=qq, top_k=top_k or 12, pool_k=30,
                        **({"scope_version_ids": sc} if sc is not None else {})))()
                    info: dict = {}
                    t = time.perf_counter()
                    kr, plan = QueryService._kag_scope(stub, q["question"], None, None, r12, info)
                    kdt = time.perf_counter() - t
                    kc = ctx.resolver.resolve_many([r.chunk_id for r in kr][:12])
                    rec["arms"][f"{index}:K30"] = {
                        "retrieval_s": dt12 + kdt, "kag_extra_s": kdt, "info": info.get("kag"),
                        "plan_docs": [names[index].get(v) for v in (plan.version_ids if plan else [])],
                        "plan_active": bool(plan and plan.active), "plan_mode": plan.mode if plan else None,
                        "plan_clause": plan.clause.name if plan and plan.clause else None,
                        "plan_entities": list(plan.entities) if plan else [],
                        "plan_clause_chunk_ids": list(plan.clause_chunk_ids) if plan else [],
                        "cands": [cand(c, i) for i, c in enumerate(kc)],
                        "authz_violations": sum(1 for c in kc if c.evidence_version_id not in ver_ok[index]),
                    }
            res["questions"].append(rec)
            if (qi + 1) % 10 == 0:
                print(f"  {qi+1}/{len(questions)}", flush=True)
    res["resources"] = {"vram_peak_gib": vs.peak / 2**30, "vram_base_gib": vs.base / 2**30, "peak_rss_mb": vmhwm_mb(),
                        "embed_s": type(gw).embed_seconds}
    C.GpuLedger.add("queries", type(gw).embed_seconds)
    json.dump(res, open(out_path, "w"))
    print("done; ledger", C.GpuLedger.total())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["ingest", "query"])
    ap.add_argument("--index", choices=list(ALL_INDEXES))
    ap.add_argument("--out")
    a = ap.parse_args()
    C.C2.refuse_unless_scratch()
    ingest(a.index) if a.phase == "ingest" else run_queries(a.out)


if __name__ == "__main__":
    main()
