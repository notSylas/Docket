"""M-B1 post-fix DEVELOPMENT replay and resource measurement of the PRODUCTION code path (flag off vs on).

Runs the real `QueryService` retrieval stages (explicit-scope signals, global hybrid, `_identity_leg`) against scratch COPIES of the
E-B2 scratch indexes. Retrieval only: the local Ollama embedding model embeds queries; NO generation call is made.
Everything here is DEVELOPMENT evidence (the E-A4 questions, and the three E-B2 confirmation questions that exposed the duplicate
defect). It is NOT a confirmation: the E-B2 confirmation result is frozen and is not reused as untouched evidence.

  python mb1_replay.py prepare                       # copy the scratch indexes into ~/docket-mb1 (once)
  python mb1_replay.py dev   --out OUT.json          # 188 E-A4 questions, flag off vs on
  python mb1_replay.py dups  --out OUT.json          # duplicate-attribution cases (Aduro dev; Berkshire conf-set questions)
  python mb1_replay.py rss   --flag off|on --out OUT.json [--n 60]   # one process; peak-RSS growth over the query phase
Paths: MB1_WORK (default ~/docket-mb1), MB1_SRC (default ~/docket-eb2) for the source copies."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

HOME = Path.home()
WORK = Path(os.environ.get("MB1_WORK", str(HOME / "docket-mb1")))
SRC = Path(os.environ.get("MB1_SRC", str(HOME / "docket-eb2")))
DATA = {"dev": WORK / "dev-data", "conf": WORK / "conf-data"}
POOL = 30
FINAL = 12


def vmhwm_mb() -> float:
    for line in open("/proc/self/status"):
        if line.startswith("VmHWM"):
            return int(line.split()[1]) / 1024
    return 0.0


def rss_mb() -> float:
    for line in open("/proc/self/status"):
        if line.startswith("VmRSS"):
            return int(line.split()[1]) / 1024
    return 0.0


def refuse_unless_scratch(which: str) -> None:
    d = str(DATA[which].resolve())
    if not d.startswith(str(WORK.resolve())) or "docket-backup" in d:
        raise SystemExit(f"refusing: {d} is not inside the scratch directory {WORK}")


def prepare() -> None:
    for k in ("dev", "conf"):
        if not DATA[k].exists():
            WORK.mkdir(parents=True, exist_ok=True)
            shutil.copytree(SRC / f"{k}-data", DATA[k])
            print("copied", k)


def open_service(which: str, flag: str):
    from docket.core.config import Settings
    from docket.knowledge.retrieval import hybrid as H
    from docket.interfaces.cli.context import AppContext
    from docket.intelligence.query.service import QueryService
    import ea1_common as E1

    refuse_unless_scratch(which)
    gw = E1.timed_gateway()
    ctx = AppContext.for_testing(data_dir=DATA[which], gateway=gw)
    settings = Settings(doc_identity_routing=flag, retrieval_pool_k=POOL)
    svc = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=gw, resolver=ctx.resolver,
                       settings=settings, top_k=POOL)
    return svc, ctx, gw, H


def retrieve(svc, question: str):
    """The retrieval stages of `QueryService._ask_fast` (no generation), returning (ranked chunks, trace, timings)."""
    t0 = time.perf_counter()
    signals = svc._query_signals(question, None, None)
    named_ids = list(signals.scope_version_ids) if signals is not None and svc._settings.query_scope_enabled else []
    scope_ids, _outside = svc._combine_scope(named_ids, None)
    doc_layer = svc._get_doc_layer()
    info: dict = {}
    ranked = svc._hybrid(question, None, scope_ids)
    t1 = time.perf_counter()
    if doc_layer is not None and doc_layer.identity_on and not named_ids:
        ranked = svc._identity_leg(doc_layer, question, None, scope_ids, ranked, info)
    t2 = time.perf_counter()
    return ranked, info.get("identity"), {"named": bool(named_ids), "global_s": t1 - t0, "leg_s": t2 - t1}


def cands(ctx, ranked):
    chunks = ctx.resolver.resolve_many([r.chunk_id for r in ranked][:POOL])
    return [{"id": c.chunk_id, "rank": i, "text": c.text, "src": c.source_display_name, "ver": c.evidence_version_id} for i, c in enumerate(chunks)]


def load_questions(which: str):
    import json as _j

    m = _j.load(open(HERE / ("ea4_manifest.json" if which == "dev" else "eb2_questions.json")))
    out = []
    for q in m["questions"]:
        d = dict(q)
        d["gold"] = [(s, doc.lower()) for s, doc in q["gold"]]
        d["gold_docs"] = [x.lower() for x in q["gold_docs"]]
        out.append(d)
    return out


def version_names(engine):
    from sqlalchemy import text

    with engine.connect() as c:
        return {r[0]: Path(r[1] or "").name.lower() for r in c.execute(text("SELECT id, file_path FROM evidence_versions"))}


def score(gold, cs):
    import ea2_common as C2

    return C2.metrics(gold, cs)


def equivalent_names(engine) -> dict:
    """file name (lower) -> set of file names with the SAME evidence content hash (byte-identical copies). Used only for the
    content-equivalent sensitivity metric; identity decisions never use it."""
    from sqlalchemy import text

    groups: dict = {}
    with engine.connect() as c:
        for h, p in c.execute(text("SELECT content_hash, file_path FROM evidence_versions")):
            groups.setdefault(h, set()).add(Path(p or "").name.lower())
    return {n: g for g in groups.values() for n in g}


def score_equivalent(gold, cs, eq):
    """Same metric with a hit on a byte-identical copy of the gold document counted as a hit (sensitivity only)."""
    gd = {d for _, d in gold}
    remap = {}
    for d in gd:
        for n in eq.get(d, {d}):
            remap[n] = d
    cs2 = [dict(c, src=remap.get(Path(c["src"]).name.lower(), c["src"])) for c in cs]
    return score(gold, cs2)


def run_dev(out_path: str, limit: int | None = None) -> None:
    qs = load_questions("dev")[:limit]
    res = {"label": "post-fix DEVELOPMENT replay (E-A4 questions); not confirmation", "questions": []}
    arms = {}
    for flag in ("off", "on"):
        arms[flag] = open_service("dev", flag)
    names = version_names(arms["off"][1].engine)
    eq = equivalent_names(arms["off"][1].engine)
    arms["off"][2].embed("warm up")
    for i, q in enumerate(qs):
        rec = {k: q[k] for k in ("id", "style", "phrasing", "category", "format") if k in q}
        rec["gold_docs"] = q["gold_docs"]
        for flag in ("off", "on"):
            svc, ctx, gw, _H = arms[flag]
            ranked, trace, tm = retrieve(svc, q["question"])
            cs = cands(ctx, ranked)
            m = score(q["gold"], cs)
            me = score_equivalent(q["gold"], cs, eq)
            rec[flag] = {"metrics": {k: m[k] for k in ("all@12", "recall@12", "pool_all", "top1_gold_doc", "doc_missing_in_pool", "src_precision@12")},
                         "equiv_all12": me["all@12"],
                         "trace": trace, "time": tm, "top12_src": [c["src"] for c in cs[:FINAL]], "ver12": [c["ver"] for c in cs[:FINAL]]}
            if trace and trace.get("version_ids"):
                routed = [names.get(v, "") for v in trace["version_ids"]]
                shadow = [names.get(x, "") for v in trace.get("shadow_version_ids", {}).values() for x in v]
                rec[flag]["routed_names"] = routed
                rec[flag]["shadow_names"] = shadow
        res["questions"].append(rec)
        if (i + 1) % 20 == 0:
            print(f"  {i+1}/{len(qs)}", flush=True)
    res["embed_s"] = type(arms["off"][2]).embed_seconds
    json.dump(res, open(out_path, "w"))
    print("done; embed seconds", res["embed_s"])


def run_dups(out_path: str) -> None:
    """Before/after attribution on the duplicate cases. `before` = the recorded frozen E-B2 arm B top 12 (from the preserved CSV/JSON),
    `after` = the production code path with the flag on, re-run now."""
    out = {"label": "post-fix DEVELOPMENT replay of the duplicate-attribution cases; not confirmation", "cases": []}
    conf = load_questions("conf")
    dev = load_questions("dev")
    wanted = [("conf", q) for q in conf if "berkshire" in q["id"].lower()] + [("dev", q) for q in dev if "adurobiotech" in q["id"].lower()]
    svcs = {}
    for which in ("dev", "conf"):
        svcs[which] = open_service(which, "on")
        svcs[which + "_off"] = open_service(which, "off")
        svcs[which][2].embed("warm up")
    for which, q in wanted:
        svc, ctx, gw, _H = svcs[which]
        names = version_names(ctx.engine)
        case = {"set": which, "id": q["id"], "question_quotes_file": q["style"] == "exact_filename" or "contract file" in q["question"].lower()}
        for tag, key in (("flag_on", which), ("flag_off", which + "_off")):
            s, c, g, _ = svcs[key]
            ranked, trace, tm = retrieve(s, q["question"])
            cs = cands(c, ranked)
            m = score(q["gold"], cs)
            case[tag] = {"all@12": m["all@12"], "named_scope": tm["named"], "trace": trace,
                         "top12_files": [n for n in (Path(x["src"]).name for x in cs[:FINAL])][:6],
                         "gold_doc_in_top12": any(Path(x["src"]).name.lower() == q["gold_docs"][0] for x in cs[:FINAL])}
        out["cases"].append(case)
    json.dump(out, open(out_path, "w"), indent=1)
    print(json.dumps(out, indent=1)[:3000])


def run_rss(flag: str, out_path: str, n: int) -> None:
    """One process: warm the embedding client, table and a global query, then measure the PEAK RSS GROWTH (VmHWM) over a fixed
    batch of queries (the specified metric), plus per-query latency."""
    qs = load_questions("dev")[:n]
    svc, ctx, gw, _H = open_service("dev", flag)
    gw.embed("warm up")
    svc._hybrid("warm up query about governing law", None, None)            # loads the vector table and FTS before measuring
    rss0, hwm0 = rss_mb(), vmhwm_mb()
    lat = []
    for q in qs:
        t = time.perf_counter()
        ranked, trace, tm = retrieve(svc, q["question"])
        ctx.resolver.resolve_many([r.chunk_id for r in ranked][:FINAL])
        lat.append(time.perf_counter() - t)
    rss1, hwm1 = rss_mb(), vmhwm_mb()
    lat.sort()
    rec = {"flag": flag, "n": len(qs), "rss_before_mb": rss0, "rss_after_mb": rss1, "vmhwm_before_mb": hwm0, "vmhwm_after_mb": hwm1,
           "peak_rss_growth_mb": hwm1 - hwm0, "rss_growth_mb": rss1 - rss0, "p50_s": lat[len(lat) // 2], "p95_s": lat[int(len(lat) * 0.95) - 1],
           "mean_s": sum(lat) / len(lat), "embed_s": type(gw).embed_seconds}
    json.dump(rec, open(out_path, "w"))
    print(json.dumps(rec))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["prepare", "dev", "dups", "rss"])
    ap.add_argument("--out")
    ap.add_argument("--flag", default="off")
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    if a.phase == "prepare":
        prepare()
    elif a.phase == "dev":
        run_dev(a.out, a.limit)
    elif a.phase == "dups":
        run_dups(a.out)
    else:
        run_rss(a.flag, a.out, a.n)


if __name__ == "__main__":
    main()
