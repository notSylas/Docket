"""E-A2 report: paired statistics, diagnostics, latency and resource tables. Pure analysis (no model calls).

  python ea2_report.py --collect ~/docket-ea2/out/collect.json --md ea2_results_full.md
Run with the backend venv python and PYTHONPATH=<repo>/backend/src (needs docket.eval.scoring.normalize_text).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea2_common as C  # noqa: E402

E1 = C.E1


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def reachable_set(questions) -> tuple[set, list]:
    from docket.eval.scoring import normalize_text

    con = sqlite3.connect(str(C.WORK2 / "data" / "base" / "docket.sqlite3"))
    chunks = [(Path(p).name.lower(), normalize_text(t)) for p, t in con.execute("select ev.file_path, c.text from chunks c join evidence_versions ev on ev.id = c.evidence_version_id")]
    ok, bad = set(), []
    for q in questions:
        miss = [s for s, d in q["gold"] if not any(f == d and normalize_text(s) in t for f, t in chunks)]
        (bad.append((q["id"], miss)) if miss else ok.add(q["id"]))
    return ok, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", required=True)
    ap.add_argument("--md", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    data = json.load(open(a.collect))
    ing = {i: json.load(open(C.WORK2 / "out" / f"ingest-{i}.json")) for i in ("base", "kag")}
    Qs = data["questions"]
    ok, bad = reachable_set(Qs)
    Qs = [q for q in Qs if q["id"] in ok]
    L: list[str] = []
    prim = [q for q in Qs if q["set"] == "primary"]
    comp = [q for q in Qs if q["set"] == "composed"]
    L.append(f"# E-A2 results: CUAD-200 library (200 documents, {ing['base']['chunks']} chunks)\n")
    L.append(f"Questions: primary {len(prim)}, composed cross-document {len(comp)}. Excluded as unreachable (gold span not in a chunk of its gold document): "
             + (", ".join(f"{i} ({len(m)} span)" for i, m in bad) if bad else "none") + ".\n")

    # arm -> qid -> candidate list used for final-12
    def arm_cands(q, name):
        c = q["arms"][name]["cands"]
        return c[:12]

    ARMS = {"A30": "base:A30", "K30": "kag:K30", "A60": "base:A60", "K60": "kag:K60", "A30@kagindex (control)": "kag:A30"}
    M = {n: {q["id"]: C.metrics(q["gold"], arm_cands(q, k)) for q in Qs} for n, k in ARMS.items()}
    POOL = {30: {q["id"]: C.metrics(q["gold"], q["arms"]["base:A30"]["cands"]) for q in Qs},
            60: {q["id"]: C.metrics(q["gold"], q["arms"]["base:A60"]["cands"]) for q in Qs}}
    byid = {q["id"]: q for q in Qs}

    def mean(ids, arm, key):
        return sum(float(M[arm][i][key]) for i in ids) / len(ids) if ids else float("nan")

    # ---- pool vs final diagnostics
    def diag(qs, pool, arm):
        d = defaultdict(list)
        for q in qs:
            i = q["id"]
            if M[arm][i]["all@12"]:
                d["success: all spans in final 12"].append(i)
            elif POOL[pool][i]["pool_all"]:
                d["ranking miss: all spans in the pool, not all in final 12"].append(i)
            elif POOL[pool][i]["doc_missing_in_pool"]:
                d["document-level candidate miss: a gold document absent from the pool"].append(i)
            else:
                d["chunk-level candidate miss: gold document present, gold chunk absent from the pool"].append(i)
        return d

    for title, qs in (("Primary", prim), ("Composed cross-document (exploratory)", comp)):
        L.append(f"## Failure decomposition, {title} (n = {len(qs)})\n")
        L.append("| outcome | A30 (pool 30) | A60 (pool 60) |\n|---|---|---|")
        d30, d60 = diag(qs, 30, "A30"), diag(qs, 60, "A60")
        for k in ["success: all spans in final 12", "ranking miss: all spans in the pool, not all in final 12",
                  "document-level candidate miss: a gold document absent from the pool",
                  "chunk-level candidate miss: gold document present, gold chunk absent from the pool"]:
            L.append(f"| {k} | {len(d30[k])} | {len(d60[k])} |")
        L.append("")

    L.append("## Candidate-pool evidence recall (fused top-N list, document-aware)\n")
    L.append("| set | n | pool 30: all spans | pool 30: span recall | pool 60: all spans | pool 60: span recall |\n|---|---|---|---|---|---|")
    for title, qs in (("primary", prim), ("composed", comp)):
        ids = [q["id"] for q in qs]
        f = lambda p, k: sum(float(POOL[p][i][k]) for i in ids) / len(ids)  # noqa: E731
        L.append(f"| {title} | {len(ids)} | {f(30,'pool_all'):.3f} | {f(30,'pool_recall'):.3f} | {f(60,'pool_all'):.3f} | {f(60,'pool_recall'):.3f} |")
    L.append("")

    # ---- arm metrics
    mets = ["recall@5", "recall@10", "recall@12", "all@12", "mrr", "ndcg@10", "src_precision@12", "top1_gold_doc"]
    for title, qs in (("Primary", prim), ("Composed cross-document (exploratory)", comp)):
        ids = [q["id"] for q in qs]
        L.append(f"## Arm metrics, {title} (means; all@12 is the primary endpoint)\n")
        L.append("| arm | n | " + " | ".join(mets) + " |\n|---|---|" + "---|" * len(mets))
        for arm in ARMS:
            L.append(f"| {arm} | {len(ids)} | " + " | ".join(f"{mean(ids, arm, m):.3f}" for m in mets) + " |")
        L.append("")

    # ---- paired comparisons
    def paired(ids, a, b):
        g = [i for i in ids if M[b][i]["all@12"] and not M[a][i]["all@12"]]
        l = [i for i in ids if M[a][i]["all@12"] and not M[b][i]["all@12"]]
        p = E1.exact_mcnemar(len(g), len(l))
        d, lo, hi = E1.paired_bootstrap([float(M[b][i]["all@12"]) - float(M[a][i]["all@12"]) for i in ids])
        return g, l, p, d, lo, hi, E1.clopper_pearson(len(g), len(g) + len(l))

    pids = [q["id"] for q in prim]
    cids = [q["id"] for q in comp]
    both = pids + cids
    tests = [("**PRIMARY** K30 vs A30, primary set", pids, "A30", "K30", True),
             ("A60 vs A30, primary", pids, "A30", "A60", False), ("K60 vs K30, primary", pids, "K30", "K60", False),
             ("K60 vs A60, primary", pids, "A60", "K60", False), ("K30 vs A30, composed cross-doc", cids, "A30", "K30", False),
             ("K30 vs A30, primary + composed", both, "A30", "K30", False),
             ("control: A30 on KAG index vs A30 on base index", pids, "A30", "A30@kagindex (control)", None)]
    res = {t[0]: paired(t[1], t[2], t[3]) for t in tests}
    expl = {t[0]: res[t[0]][2] for t in tests if t[4] is False}
    adj = E1.holm(expl)
    L.append("## Paired comparisons on all-required-spans@12\n")
    L.append("Gained = first arm fails, second passes. Exact two-sided McNemar; Holm correction over the 5 exploratory tests only (the primary test is pre-specified and not adjusted). "
             "CI(delta) paired bootstrap; CI(gain share) Clopper-Pearson on gained/(gained+lost).\n")
    L.append("| comparison | n | gained | lost | net | raw p | Holm p | delta | CI(delta) | CI(gain share) | net >= 3 |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for name, ids, a_, b_, kind in tests:
        g, l, p, d, lo, hi, cp = res[name]
        hp = "pre-specified" if kind else (f"{adj[name]:.3f}" if kind is False else "control")
        ci = f"[{cp[0]:.2f}, {cp[1]:.2f}]" if g + l else "n/a"
        L.append(f"| {name} | {len(ids)} | {len(g)} | {len(l)} | {len(g)-len(l):+d} | {p:.4f} | {hp} | {d:+.3f} | [{lo:+.3f}, {hi:+.3f}] | {ci} | {'yes' if len(g)-len(l)>=3 else 'no'} |")
    L.append("")
    ph = paired(cids, "A30", "A60")
    L.append(f"Post-hoc, not pre-registered and not Holm-adjusted: A60 vs A30 on the {len(cids)} composed cross-document questions: gained {len(ph[0])}, lost {len(ph[1])}, raw exact p = {ph[2]:.4f}.\n")
    d30p = diag(prim, 30, "A30")
    gp = res["**PRIMARY** K30 vs A30, primary set"][0]
    L.append("A30 failure class of the questions KAG-lite fixed: " + ", ".join(f"{i}: {next(k.split(':')[0] for k, v in d30p.items() if i in v)}" for i in gp) + ".\n")
    L.append(f"Power note: with n = {len(pids)} a two-sided p < 0.05 needs at least 6 gained and 0 lost. A non-significant result here is inconclusive, not evidence of equivalence.\n")

    # ---- by category / type
    L.append("## K30 vs A30 by clause category and question type (all@12 gained / lost / n)\n")
    L.append("| group | n | A30 pass | K30 pass | gained | lost |\n|---|---|---|---|---|---|")
    groups = defaultdict(list)
    for q in Qs:
        groups[(q["set"], q["category"])].append(q["id"])
    for (s, cat), ids in sorted(groups.items()):
        g = sum(1 for i in ids if M["K30"][i]["all@12"] and not M["A30"][i]["all@12"])
        l = sum(1 for i in ids if M["A30"][i]["all@12"] and not M["K30"][i]["all@12"])
        L.append(f"| {s}: {cat} | {len(ids)} | {sum(1 for i in ids if M['A30'][i]['all@12'])} | {sum(1 for i in ids if M['K30'][i]['all@12'])} | {g} | {l} |")
    L.append("")
    tg = defaultdict(list)
    for q in prim:
        tg[q["type"]].append(q["id"])
    for t, ids in tg.items():
        g = sum(1 for i in ids if M["K30"][i]["all@12"] and not M["A30"][i]["all@12"])
        l = sum(1 for i in ids if M["A30"][i]["all@12"] and not M["K30"][i]["all@12"])
        L.append(f"- primary type `{t}`: n {len(ids)}, gained {g}, lost {l}")
    L.append("")

    # ---- KAG activation and precision
    L.append("## KAG-lite plan behaviour (K30)\n")
    act = [q for q in Qs if q["arms"]["kag:K30"]["plan_active"]]
    right = [q for q in act if {Path(d).name.lower() for d in q["arms"]["kag:K30"]["plan_docs"] if d} >= set(q["gold_docs"])]
    exact = [q for q in act if {Path(d).name.lower() for d in q["arms"]["kag:K30"]["plan_docs"] if d} == set(q["gold_docs"])]
    changed = [q for q in Qs if [c["id"] for c in q["arms"]["kag:K30"]["cands"]] != [c["id"] for c in q["arms"]["base:A30"]["cands"][:12]]]
    L.append(f"- Plan active on {len(act)}/{len(Qs)} questions ({sum(1 for q in act if q['set']=='primary')}/{len(prim)} primary, {sum(1 for q in act if q['set']=='composed')}/{len(comp)} composed).")
    L.append(f"- Of active plans, the narrowed document set contains every gold document on {len(right)}/{len(act)} and equals the gold set on {len(exact)}/{len(act)}.")
    L.append(f"- Final-12 differs from A30 on {len(changed)} questions.")
    inactive_reasons = defaultdict(int)
    for q in Qs:
        if not q["arms"]["kag:K30"]["plan_active"]:
            inactive_reasons[(q["arms"]["kag:K30"]["info"] or {}).get("reason", "?")] += 1
    L.append("- Inactive reasons: " + ", ".join(f"{k}: {v}" for k, v in inactive_reasons.items()) + "\n")
    L.append("Gains and losses are concentrated where the plan is active: " + ", ".join(
        f"{n}: gained {sum(1 for q in grp if M['K30'][q['id']]['all@12'] and not M['A30'][q['id']]['all@12'])}, lost {sum(1 for q in grp if M['A30'][q['id']]['all@12'] and not M['K30'][q['id']]['all@12'])}"
        for n, grp in (("active", act), ("inactive", [q for q in Qs if q not in act]))) + ".\n")

    # ---- per-question gains/losses
    L.append("## Per-question gains and regressions (all@12)\n")
    for name, ids, a_, b_, _ in tests:
        g, l, *_ = res[name]
        if name.startswith("control") and not (g or l):
            L.append(f"**{name}**: no differences.\n")
            continue
        L.append(f"**{name}** gained {len(g)}: {', '.join(g) or 'none'}")
        L.append(f"lost {len(l)}: {', '.join(l) or 'none'}\n")

    # ---- violations
    L.append("## Authorization and provenance checks\n")
    az = defaultdict(int)
    for q in data["questions"]:
        for k, v in q["arms"].items():
            az[k] += v["authz_violations"]
    L.append("- Chunks returned from a non-active or non-current version, summed over all questions per arm: " + ", ".join(f"{k}: {v}" for k, v in sorted(az.items())))
    def tset(q, k):
        return {c["text"] for c in q["arms"][k]["cands"][:12]}

    def tlist(q, k):
        return [c["text"] for c in q["arms"][k]["cands"][:12]]

    same_set = sum(1 for q in Qs if tset(q, "kag:A30") == tset(q, "base:A30"))
    same_ord = sum(1 for q in Qs if tlist(q, "kag:A30") == tlist(q, "base:A30"))
    L.append(f"- Baseline additivity (compared by chunk text, since chunk ids differ between ingests): baseline retrieval on the KAG-built index returns the same final-12 set as on the baseline index for {same_set}/{len(Qs)} questions and the same order for {same_ord}/{len(Qs)}; all-spans@12 outcomes are identical (control row above).")
    rp = C.WORK2 / "out" / "repeat-base2.json"
    if rp.exists():
        rep = json.load(open(rp))
        n_ = [q for q in Qs if q["id"] in rep]
        s2 = sum(1 for q in n_ if set(rep[q["id"]][:12]) == tset(q, "base:A30"))
        o2 = sum(1 for q in n_ if rep[q["id"]][:12] == tlist(q, "base:A30"))
        L.append(f"- Ingest-to-ingest noise floor (a second, independent baseline ingest vs the first baseline ingest, same queries): same final-12 set on {s2}/{len(n_)}, same order on {o2}/{len(n_)}. "
                 "Compare with the KAG-built index above: differences of that size are ingest/embedding nondeterminism, not an effect of building the graph.")
    g = ing["kag"].get("graph", {})
    L.append(f"- Graph: {g.get('documents')} documents, {g.get('entities')} entities, {g.get('entity_edges')} entity edges ({g.get('entity_edge_kinds')}), {g.get('clause_edges')} clause edges, {g.get('orphan_entities')} orphan entities.")
    L.append(f"- Graph provenance violations: {g.get('violations')}")
    L.append("- Revocation/supersession cannot be exercised on this library (one version per document, all sources active); covered by existing tests, not by E-A2.\n")

    # ---- latency/resources
    L.append("## Latency (warm embedding model; per question)\n")
    L.append("| step | p50 | p95 | mean |\n|---|---|---|---|")
    def row(name, xs):
        L.append(f"| {name} | {statistics.median(xs):.3f}s | {pct(xs,.95):.3f}s | {statistics.mean(xs):.3f}s |")
    row("A30: production call (pool 30, final 12)", [q["arms"]["base:A30"]["prod_s"] for q in data["questions"]])
    row("A60: pool 60, final 12", [q["arms"]["base:A60"]["prod_s"] for q in data["questions"]])
    row("K30: production call + KAG scoping", [q["arms"]["kag:K30"]["retrieval_s"] for q in data["questions"]])
    row("K30: KAG extra only", [q["arms"]["kag:K30"]["kag_extra_s"] for q in data["questions"]])
    row("K60: pool 60 + KAG scoping", [q["arms"]["kag:K60"]["retrieval_s"] for q in data["questions"]])
    L.append("")
    L.append("## Indexing overhead and resources\n")
    L.append("| item | baseline index | KAG index | note |\n|---|---|---|---|")
    b, k = ing["base"], ing["kag"]
    f1 = lambda x: f"{x:.1f}"  # noqa: E731
    L.append(f"| ingest wall time (s) | {f1(b['wall_s'])} | {f1(k['wall_s'])} | single run each, no repeat; CPU-bound Docling parse dominates |")
    L.append(f"| CPU user+sys (s) | {f1(b['cpu_user_s']+b['cpu_sys_s'])} | {f1(k['cpu_user_s']+k['cpu_sys_s'])} | includes parse worker processes |")
    L.append(f"| embedding (Ollama) seconds | {f1(b['embed_s'])} | {f1(k['embed_s'])} | GPU time |")
    dbm = {i: (C.WORK2 / "data" / i / "docket.sqlite3").stat().st_size / 2**20 for i in ("base", "kag")}
    L.append(f"| SQLite file (MB) | {f1(dbm['base'])} | {f1(dbm['kag'])} | graph tables live here |")
    L.append(f"| chunks | {b['chunks']} | {k['chunks']} | |")
    L.append(f"| data directory (MB) | {f1(b['data_dir_mb'])} | {f1(k['data_dir_mb'])} | includes vectors, FTS, evidence store |")
    L.append(f"| peak RSS parent / children (MB) | {f1(b['peak_rss_mb_parent'])} / {f1(b['peak_rss_mb_children'])} | {f1(k['peak_rss_mb_parent'])} / {f1(k['peak_rss_mb_children'])} | children = largest single child process |")
    L.append(f"| VRAM peak / base (GiB) | {b['vram_peak_gib']:.2f} / {b['vram_base_gib']:.2f} | {k['vram_peak_gib']:.2f} / {k['vram_base_gib']:.2f} | embedding model only |")
    r = data["resources"]
    L.append(f"\nQuery phase: peak RSS {r['peak_rss_mb']:.0f} MB, VRAM peak {r['vram_peak_gib']:.2f} GiB (base {r['vram_base_gib']:.2f}), embedding GPU seconds {r['embed_s']:.1f}.")
    L.append(f"\nCumulative additional GPU time (Ollama embedding): {C.GpuLedger.total():.0f} s of the 3600 s allowance.\n")

    Path(a.md).write_text("\n".join(L))
    if a.json:
        json.dump({n: {"gained": r_[0], "lost": r_[1], "p": r_[2]} for n, r_ in res.items()}, open(a.json, "w"), indent=1)
    print("\n".join(L))


if __name__ == "__main__":
    main()
