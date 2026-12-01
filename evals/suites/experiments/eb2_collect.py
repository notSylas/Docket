"""E-B2 collection: ingest the confirmation scratch library, and run arms A/B/C for the development (E-A4) or confirmation set.

  DOCKET_DATA_DIR=~/docket-eb2/<dir> python eb2_collect.py ingest --lib conf
  DOCKET_DATA_DIR=~/docket-eb2/<dir> python eb2_collect.py query --set dev|conf --out ~/docket-eb2/out/<set>.json [--scope-test]
Retrieval only: embeddings by the existing local Ollama embedding model; no generation workload. Scratch directories only."""
from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eb2_common as C  # noqa: E402
from ea1_rerank import VramSampler  # noqa: E402
from ea2_collect import dir_mb, vmhwm_mb  # noqa: E402

BUDGET_S = 2400.0
DATA = {"dev": C.WORK / "dev-data", "conf": C.WORK / "conf-data"}
CORPUS = {"conf": C.WORK / "corpus" / "conf"}
MANIFEST = {"dev": C.EXP / "ea4_manifest.json", "conf": C.EXP / "eb2_questions.json"}


def open_ctx(which: str, gw):
    from docket.interfaces.cli.context import AppContext

    ctx = AppContext.for_testing(data_dir=DATA[which], gateway=gw)
    return ctx, ctx.vector_writer.table


def questions(which: str) -> list[dict]:
    m = json.load(open(MANIFEST[which]))
    out = []
    for q in m["questions"]:
        d = dict(q)
        d["gold"] = [(s, doc.lower()) for s, doc in q["gold"]]
        d["gold_docs"] = [x.lower() for x in q["gold_docs"]]
        out.append(d)
    return out


def ingest() -> None:
    from docket.eval.runner import EvalRunner

    gw = C.E1.timed_gateway()
    data = DATA["conf"]
    if data.exists():
        shutil.rmtree(data)
    os.environ["DOCKET_KAG_SCOPING"] = "on"      # builds the document layer + clause tags at ingest only; arms never call KAG-lite scoping
    t0, c0 = time.time(), os.times()
    with VramSampler() as vs:
        with EvalRunner(CORPUS["conf"], gateway=gw, data_dir=data) as r:
            r.ingest()
            fails = list(r.ingest_failures)
            n_chunks = len(r._indexed_text)
    c1 = os.times()
    rec = {"wall_s": time.time() - t0, "cpu_s": c1.user - c0.user + c1.children_user - c0.children_user, "embed_s": type(gw).embed_seconds,
           "peak_rss_mb_parent": vmhwm_mb(), "peak_rss_mb_children": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024,
           "vram_peak_gib": vs.peak / 2**30, "chunks": n_chunks, "failures": fails, "sqlite_mb": (data / "docket.sqlite3").stat().st_size / 2**20,
           "data_dir_mb": dir_mb(data)}
    C.GpuLedger.add("ingest conf", type(gw).embed_seconds)
    (C.WORK / "out").mkdir(exist_ok=True)
    json.dump(rec, open(C.WORK / "out" / "ingest-conf.json", "w"), indent=1)
    print(json.dumps(rec, indent=1)[:900])


def query(which: str, out_path: str, scope_test: bool) -> None:
    import random

    from docket.infra.retrieval import hybrid as H
    from eb2_arms import Arms

    gw = C.E1.timed_gateway()
    ctx, table = open_ctx(which, gw)
    eligible = set(H._eligible_version_ids(ctx.engine))
    arms = Arms(ctx, table, gw, eligible)
    gw.embed("warm up")
    qs = questions(which)
    res = {"set": which, "questions": [], "n_docs": arms.ix.n_docs}
    rss0 = vmhwm_mb()
    with VramSampler() as vs:
        for i, q in enumerate(qs):
            if C.GpuLedger.total() + type(gw).embed_seconds > BUDGET_S:
                sys.exit("GPU budget exhausted")
            rec = {k: v for k, v in q.items() if k not in ("gold",)}
            rec["gold"] = q["gold"]
            r = arms.run(q["question"])
            rec["res"] = r
            res["questions"].append(rec)
            if (i + 1) % 20 == 0:
                print(f"  {i+1}/{len(qs)}", flush=True)
        # authorization / explicit-scope safety test: random 60% scope; every returned chunk must lie inside it
        if scope_test:
            rng = random.Random(7)
            vers = sorted(eligible)
            st = {"questions": 0, "violations": 0, "routed_outside_scope": 0}
            for q in rng.sample(qs, min(60, len(qs))):
                scope = set(rng.sample(vers, int(len(vers) * 0.6)))
                r = arms.run(q["question"], scope)
                st["questions"] += 1
                for arm in ("A", "B", "C"):
                    st["violations"] += sum(1 for c in r[arm]["pool"] if c["ver"] not in scope)
            res["scope_test"] = st
    res["resources"] = {"vram_peak_gib": vs.peak / 2**30, "vram_base_gib": vs.base / 2**30, "peak_rss_mb": vmhwm_mb(), "rss_before_mb": rss0,
                        "embed_s": type(gw).embed_seconds, "router_docs": arms.ix.n_docs}
    C.GpuLedger.add(f"query {which}", type(gw).embed_seconds)
    json.dump(res, open(out_path, "w"))
    print("done; ledger", C.GpuLedger.total())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["ingest", "query"])
    ap.add_argument("--set", choices=["dev", "conf"], default="conf")
    ap.add_argument("--out")
    ap.add_argument("--scope-test", action="store_true")
    a = ap.parse_args()
    C.refuse_unless_scratch()
    ingest() if a.phase == "ingest" else query(a.set, a.out, a.scope_test)


if __name__ == "__main__":
    main()
