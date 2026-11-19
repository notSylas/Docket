"""E-A1 step 1: build indexes and collect fused top-30 candidates per question and per index variant.

Usage (backend venv python; scratch data dir REQUIRED):
  DOCKET_DATA_DIR=~/docket-ea1/tmp-home python ea1_collect.py --role dev --out ~/docket-ea1/out/collect-dev.json
  options: --groups syn,g1c,cuad  --variants no_prefix,file_only,...  --no-kag

Per group: ingest the corpus once into data/<group>/base (KAG graph built: additive tables only), then
build each prefix variant by copying that data dir and running the production reindex with the index-text
function patched in this process. Questions are only retrieved for the requested --role.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea1_common as C  # noqa: E402

BUDGET_S = 3300.0
ACC = [0.0]  # embed seconds already booked to the ledger by ingest/reindex


def check_budget():
    if C.GpuLedger.total() > BUDGET_S:
        sys.exit(f"GPU budget exhausted ({C.GpuLedger.total():.0f}s > {BUDGET_S:.0f}s)")


def ingest_base(group: str, gw) -> Path:
    from docket.eval.runner import EvalRunner

    data = C.WORK / "data" / group / "base"
    if (data / ".ingested").exists():
        return data
    if data.exists():
        shutil.rmtree(data)
    os.environ["DOCKET_KAG_SCOPING"] = "on"  # build the (additive) KAG graph at ingest; query flag untouched
    t0 = time.time()
    e0 = type(gw).embed_seconds
    with EvalRunner(C.GROUPS[group], gateway=gw, data_dir=data) as r:
        r.ingest()
        fails = list(r.ingest_failures)
    dt = time.time() - t0
    emb = type(gw).embed_seconds - e0
    C.GpuLedger.add(f"ingest {group}", emb)
    ACC[0] += emb
    (data / ".ingested").write_text(json.dumps({"wall_s": dt, "embed_s": emb, "failures": fails}))
    print(f"[{group}] ingested wall={dt:.0f}s embed={emb:.0f}s failures={fails}", flush=True)
    return data


def build_variant(group: str, variant: str, gw) -> Path:
    base = C.WORK / "data" / group / "base"
    dst = C.WORK / "data" / group / variant
    if (dst / ".built").exists():
        return dst
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(base, dst)
    import docket.infra.index.reindex as R
    from docket.interfaces.cli.context import AppContext
    from docket.infra.parsing.tokens import get_token_counter

    orig = R.index_text_for_chunk
    R.index_text_for_chunk = C.variant_fn(variant)
    e0 = type(gw).embed_seconds
    t0 = time.time()
    try:
        ctx = AppContext.for_testing(data_dir=dst, gateway=gw)
        s = ctx.settings
        res = R.reindex(
            engine=ctx.engine, db_path=s.lancedb_path, gateway=gw, manifest_path=s.index_manifest_path,
            embed_model=s.embed_model, batch_size=s.embed_batch_size, tokenizer=get_token_counter().name,
        )
        ctx.engine.dispose()
    finally:
        R.index_text_for_chunk = orig
    emb = type(gw).embed_seconds - e0
    C.GpuLedger.add(f"reindex {group}/{variant}", emb)
    ACC[0] += emb
    (dst / ".built").write_text(json.dumps({"wall_s": time.time() - t0, "embed_s": emb, "result": str(res)}))
    print(f"[{group}/{variant}] reindexed wall={time.time()-t0:.0f}s embed={emb:.0f}s {res}", flush=True)
    return dst


def open_ctx(data: Path, gw):
    from docket.interfaces.cli.context import AppContext

    ctx = AppContext.for_testing(data_dir=data, gateway=gw)
    return ctx, ctx.vector_writer.table


def cand_record(c, rank, score):
    return {"id": c.chunk_id, "rank": rank, "score": score, "text": c.text, "src": c.source_display_name,
            "loc": c.location, "ctx": list(c.context or [])}


def retrieve(ctx, table, gw, question, top_k, pool_k=30):
    from docket.infra.retrieval.hybrid import hybrid_search

    t = time.perf_counter()
    ranked = hybrid_search(engine=ctx.engine, table=table, gateway=gw, query=question, top_k=top_k, pool_k=pool_k)
    return ranked, time.perf_counter() - t


def kag_arm(ctx, table, gw, question, ranked12):
    """Real production KAG-lite scoping code, driven through a stub carrying only what it reads."""
    from docket.infra.retrieval.hybrid import hybrid_search
    from docket.services.query.service import QueryService

    stub = SimpleNamespace(_engine=ctx.engine, _top_k=12)

    def _hybrid(q, standalone, scope_ids, top_k=None):
        return hybrid_search(engine=ctx.engine, table=table, gateway=gw, query=q, top_k=top_k or 12,
                             pool_k=30, **({"scope_version_ids": scope_ids} if scope_ids is not None else {}))

    stub._hybrid = _hybrid
    info: dict = {}
    t = time.perf_counter()
    out = QueryService._kag_scope(stub, question, None, None, ranked12, info)
    ranked, plan = out
    return ranked, info.get("kag"), time.perf_counter() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=["dev", "heldout", "guard"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--groups", default=None)
    ap.add_argument("--variants", default=",".join(C.VARIANTS))
    ap.add_argument("--no-kag", action="store_true")
    ap.add_argument("--limit", type=int, default=None, help="smoke test: questions per set")
    a = ap.parse_args()
    C.refuse_unless_scratch()
    gw = C.timed_gateway()
    variants = [v for v in a.variants.split(",") if v]
    qsets = [q for q in C.QSETS if q.role == a.role]
    if a.groups:
        qsets = [q for q in qsets if q.group in a.groups.split(",")]
    result = {"role": a.role, "variants": variants, "questions": [], "env": {
        "embed_model": os.environ.get("DOCKET_EMBED_MODEL", "default"), "top_k_final": 12, "pool_k": 30}}
    for group in sorted({q.group for q in qsets}):
        check_budget()
        ingest_base(group, gw)
        for v in variants:
            check_budget()
            build_variant(group, v, gw)
        contexts = {"base": open_ctx(C.WORK / "data" / group / "base", gw)}
        contexts["base_repeat"] = contexts["base"]  # noise control: same index, independent retrieval call
        for v in variants:
            contexts[v] = open_ctx(C.WORK / "data" / group / v, gw)
        # warm the embedding model so cold-load is not charged to the first question
        contexts["base"][0].gateway.embed("warm up")
        for qs in [q for q in qsets if q.group == group]:
            questions = C.load_questions(qs)[: a.limit]
            print(f"[{group}] set={qs.name} role={qs.role} questions={len(questions)}", flush=True)
            for qi, q in enumerate(questions):
                check_budget()
                rec = {"set": qs.name, "group": group, "role": qs.role, "id": q.id, "type": q.type.value,
                       "question": q.question, "spans": list(q.gold_spans), "gold_docs": list(q.source_documents),
                       "arms": {}}
                for name, (ctx, table) in contexts.items():
                    e0 = type(gw).embed_seconds
                    ranked30, dt = retrieve(ctx, table, gw, q.question, 30)
                    chunks = ctx.resolver.resolve_many([r.chunk_id for r in ranked30])
                    arm = {"retrieval_s": dt, "cands": [cand_record(c, i, r.score) for i, (c, r) in enumerate(zip(chunks, ranked30))]}
                    if name == "base":
                        ranked12, _ = retrieve(ctx, table, gw, q.question, 12)
                        p12 = [r.chunk_id for r in ranked12]
                        arm["prod12_equals_prefix"] = p12 == [r.chunk_id for r in ranked30[:12]]
                        arm["prod12_same_set"] = set(p12) == {r.chunk_id for r in ranked30[:12]}
                        if not a.no_kag:
                            kr, kinfo, kdt = kag_arm(ctx, table, gw, q.question, ranked12)
                            kc = ctx.resolver.resolve_many([r.chunk_id for r in kr][:12])
                            arm["kag"] = {"info": kinfo, "kag_s": kdt, "cands": [cand_record(c, i, 0.0) for i, c in enumerate(kc)]}
                    rec["arms"][name] = arm
                result["questions"].append(rec)
                if (qi + 1) % 10 == 0:
                    print(f"  {qi+1}/{len(questions)}", flush=True)
        for ctx, _ in {id(v[0]): v for v in contexts.values()}.values():
            ctx.engine.dispose()
        json.dump(result, open(a.out, "w"))
    C.GpuLedger.add(f"query-embeddings role={a.role}", type(gw).embed_seconds - ACC[0])
    json.dump(result, open(a.out, "w"))
    print("done; ledger seconds:", C.GpuLedger.total())


if __name__ == "__main__":
    main()
