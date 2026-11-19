"""E-A2 collect: ingest the scratch copy of lib200 (baseline index and KAG index), measure indexing cost,
check graph provenance, then record fused candidate lists per question and arm.

  DOCKET_DATA_DIR=~/docket-ea2/tmp-home python ea2_collect.py ingest --index base|kag
  DOCKET_DATA_DIR=~/docket-ea2/tmp-home python ea2_collect.py query --out ~/docket-ea2/out/collect.json
Retrieval only; scratch only; the original library is never opened.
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
import ea2_common as C  # noqa: E402
from ea1_rerank import VramSampler  # noqa: E402

BUDGET_S = 3300.0


def vmhwm_mb() -> float:
    for line in open("/proc/self/status"):
        if line.startswith("VmHWM"):
            return int(line.split()[1]) / 1024
    return 0.0


def dir_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 2**20


def ingest(index: str) -> None:
    from docket.eval.runner import EvalRunner

    gw = C.E1.timed_gateway()
    data = C.WORK2 / "data" / index
    if data.exists():
        shutil.rmtree(data)
    os.environ["DOCKET_KAG_SCOPING"] = "on" if index == "kag" else "off"  # base2 = second baseline ingest (ingest-noise control)
    t0, c0 = time.time(), os.times()
    with VramSampler() as vs:
        with EvalRunner(C.CORPUS, gateway=gw, data_dir=data) as r:
            r.ingest()
            fails = list(r.ingest_failures)
            n_chunks = len(r._indexed_text)
    c1 = os.times()
    rec = {
        "index": index, "wall_s": time.time() - t0, "cpu_user_s": c1.user - c0.user + c1.children_user - c0.children_user,
        "cpu_sys_s": c1.system - c0.system + c1.children_system - c0.children_system, "embed_s": type(gw).embed_seconds,
        "peak_rss_mb_parent": vmhwm_mb(), "peak_rss_mb_children": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024,
        "vram_peak_gib": vs.peak / 2**30, "vram_base_gib": vs.base / 2**30, "chunks": n_chunks, "failures": fails,
        "db_mb": (data / "docket.sqlite3").stat().st_size / 2**20,
        "data_dir_mb": dir_mb(data),
    }
    C.GpuLedger.add(f"ingest {index}", type(gw).embed_seconds)
    if index == "kag":
        rec["graph"] = graph_check(data, gw)
    (C.WORK2 / "out").mkdir(exist_ok=True)
    json.dump(rec, open(C.WORK2 / "out" / f"ingest-{index}.json", "w"), indent=1)
    print(json.dumps(rec, indent=1)[:1500])


def open_ctx(index: str, gw):
    from docket.interfaces.cli.context import AppContext

    ctx = AppContext.for_testing(data_dir=C.WORK2 / "data" / index, gateway=gw)
    return ctx, ctx.vector_writer.table


def graph_check(data: Path, gw) -> dict:
    """Provenance of the KAG graph: edges must point at real chunks of the same version."""
    from sqlalchemy import text
    from docket.eval.scoring import normalize_text

    ctx, _ = open_ctx("kag", gw)
    out: dict = {}
    with ctx.engine.connect() as c:
        q = lambda s: c.execute(text(s)).all()  # noqa: E731
        out["documents"] = q("select count(*) from documents")[0][0]
        out["entities"] = q("select count(*) from kag_entities")[0][0]
        out["entity_edges"] = q("select count(*) from kag_document_entities")[0][0]
        out["clause_edges"] = q("select count(*) from kag_document_clauses")[0][0]
        out["orphan_entities"] = q("select count(*) from kag_entities e where not exists (select 1 from kag_document_entities d where d.entity_id=e.id)")[0][0]
        rows = q("select d.entity_id, d.chunk_id, d.span_start, d.span_end, d.evidence_kind, doc.evidence_version_id, ch.evidence_version_id, ch.text "
                 "from kag_document_entities d join documents doc on doc.id=d.document_id left join chunks ch on ch.id=d.chunk_id")
        viol = {"edge_chunk_missing": 0, "edge_chunk_other_version": 0, "span_out_of_range": 0, "span_slice_empty": 0}
        kinds: dict = {}
        for _e, cid, s, e, kind, dver, cver, ctext in rows:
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


def retrieve(ctx, table, gw, q, top_k, pool_k):
    from docket.infra.retrieval.hybrid import hybrid_search

    t = time.perf_counter()
    ranked = hybrid_search(engine=ctx.engine, table=table, gateway=gw, query=q, top_k=top_k, pool_k=pool_k)
    return ranked, time.perf_counter() - t


def cand(c, i):
    return {"id": c.chunk_id, "rank": i, "text": c.text, "src": c.source_display_name, "ver": c.evidence_version_id}


def run_queries(out_path: str) -> None:
    from sqlalchemy import text
    from docket.infra.retrieval import hybrid as H
    from docket.services.query.service import QueryService

    gw = C.E1.timed_gateway()
    primary = C.primary_questions()
    questions = primary + C.composed_questions(primary)
    ctxs = {i: open_ctx(i, gw) for i in ("base", "kag")}
    ctxs["base"][0].gateway.embed("warm up")
    res = {"questions": [], "env": {"pools": [30, 60], "final": 12}, "n_primary": len(primary)}
    ver_ok = {}
    names = {}
    for i, (ctx, _) in ctxs.items():
        ver_ok[i] = set(H._eligible_version_ids(ctx.engine))
        with ctx.engine.connect() as c:
            names[i] = {r[0]: r[1] for r in c.execute(text("select id, file_path from evidence_versions")).all()}
    with VramSampler() as vs:
        for qi, q in enumerate(questions):
            if C.GpuLedger.total() + type(gw).embed_seconds > BUDGET_S:
                sys.exit("GPU budget exhausted")
            rec = {k: q[k] for k in ("id", "set", "type", "category", "question", "gold", "gold_docs")}
            rec["arms"] = {}
            for index in ("base", "kag"):
                ctx, table = ctxs[index]
                for pool in (30, 60):
                    ranked, dt = retrieve(ctx, table, gw, q["question"], pool, pool)
                    chunks = ctx.resolver.resolve_many([r.chunk_id for r in ranked])
                    arm = {"retrieval_s": dt, "cands": [cand(c, i) for i, c in enumerate(chunks)]}
                    arm["authz_violations"] = sum(1 for c in chunks if c.evidence_version_id not in ver_ok[index])
                    if index == "base" or True:
                        r12, dt12 = retrieve(ctx, table, gw, q["question"], 12, pool)
                        arm["prod_s"] = dt12
                        arm["prod12_same_set"] = {r.chunk_id for r in r12} == {r.chunk_id for r in ranked[:12]}
                    rec["arms"][f"{index}:A{pool}"] = arm
                    if index == "kag":
                        stub = SimpleNamespace(_engine=ctx.engine, _top_k=12)
                        stub._hybrid = (lambda ctx=ctx, table=table, pool=pool: lambda qq, st, sc, top_k=None: H.hybrid_search(
                            engine=ctx.engine, table=table, gateway=gw, query=qq, top_k=top_k or 12, pool_k=pool,
                            **({"scope_version_ids": sc} if sc is not None else {})))()
                        info: dict = {}
                        t = time.perf_counter()
                        kr, plan = QueryService._kag_scope(stub, q["question"], None, None, r12, info)
                        kdt = time.perf_counter() - t
                        kc = ctx.resolver.resolve_many([r.chunk_id for r in kr][:12])
                        rec["arms"][f"kag:K{pool}"] = {
                            "retrieval_s": dt12 + kdt, "kag_extra_s": kdt, "info": info.get("kag"),
                            "plan_docs": [names["kag"].get(v) for v in (plan.version_ids if plan else [])],
                            "plan_active": bool(plan and plan.active),
                            "cands": [cand(c, i) for i, c in enumerate(kc)],
                            "authz_violations": sum(1 for c in kc if c.evidence_version_id not in ver_ok["kag"]),
                        }
            res["questions"].append(rec)
            if (qi + 1) % 10 == 0:
                print(f"  {qi+1}/{len(questions)}", flush=True)
    res["resources"] = {"vram_peak_gib": vs.peak / 2**30, "vram_base_gib": vs.base / 2**30, "peak_rss_mb": vmhwm_mb(),
                        "embed_s": type(gw).embed_seconds}
    C.GpuLedger.add("queries", type(gw).embed_seconds)
    json.dump(res, open(out_path, "w"))
    print("done; ledger", C.GpuLedger.total())


def run_repeat(out_path: str) -> None:
    """A30 retrieval on the second baseline ingest, for an ingest-to-ingest noise floor."""
    gw = C.E1.timed_gateway()
    primary = C.primary_questions()
    questions = primary + C.composed_questions(primary)
    ctx, table = open_ctx("base2", gw)
    ctx.gateway.embed("warm up")
    out = {}
    for q in questions:
        ranked, _ = retrieve(ctx, table, gw, q["question"], 30, 30)
        out[q["id"]] = [c.text for c in ctx.resolver.resolve_many([r.chunk_id for r in ranked])]
    C.GpuLedger.add("repeat queries", type(gw).embed_seconds)
    json.dump(out, open(out_path, "w"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["ingest", "query", "repeat"])
    ap.add_argument("--index", choices=["base", "kag", "base2"])
    ap.add_argument("--out")
    a = ap.parse_args()
    C.refuse_unless_scratch()
    if a.phase == "ingest":
        ingest(a.index)
    elif a.phase == "query":
        run_queries(a.out)
    else:
        run_repeat(a.out)


if __name__ == "__main__":
    main()
