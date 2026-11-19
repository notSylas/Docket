"""E-A3 report: evaluates the pre-registered rules mechanically, then diagnostics. Pure analysis (no model calls).

  python ea3_report.py --collect ~/docket-ea3/out/collect.json --md ea3_results_full.md
Backend venv python, PYTHONPATH=<repo>/backend/src. Rules are those of ea3_preregistration.md; thresholds below are copied from it.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea3_common as C  # noqa: E402

E1 = C.E1
# --- pre-registered thresholds (ea3_preregistration.md) ---
MIN_NET, ALPHA, MAX_LOST, MAX_LOST_FRAC_OF_GAINS, REPLICATE_MIN_NET = 5, 0.05, 3, 1 / 3, 3
KAG_P50_MAX, KAG_P95_MAX, INGEST_OVERHEAD_MAX, SQLITE_GROWTH_MAX, RSS_GROWTH_MAX = 0.10, 0.25, 0.15, 0.15, 0.20


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def wilson(k, n, z=1.96):
    return E1.exact_mcnemar and (lambda p: ((p + z * z / (2 * n)) / (1 + z * z / n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n),
                                            (p + z * z / (2 * n)) / (1 + z * z / n) + z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)))(k / n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", required=True)
    ap.add_argument("--md", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    data = json.load(open(a.collect))
    ing = {i: json.load(open(C.WORK3 / "out" / f"ingest-{i}.json")) for i in ("base", "kag", "base2", "kag2")}
    Qs = data["questions"]
    L: list[str] = []
    man = json.load(open(C.MANIFEST))
    L.append(f"# E-A3 results: independent CUAD confirmation ({len(Qs)} questions, {man['summary']['contracts_with_questions']} contracts, 200-document library)\n")
    L.append(f"Manifest built from git {man['built_from_git']}; library tree sha256 {man['library_tree_sha256'][:16]}...; label provenance: {man['label_provenance']}.\n")

    ARM = {"A": "base:A30", "K": "kag:K30", "A2": "base2:A30", "K2": "kag2:K30", "Akag": "kag:A30", "A2kag": "kag2:A30"}
    M = {n: {q["id"]: C.metrics([tuple(g) for g in q["gold"]], q["arms"][k]["cands"][:12]) for q in Qs} for n, k in ARM.items()}
    POOL = {q["id"]: C.metrics([tuple(g) for g in q["gold"]], q["arms"]["base:A30"]["cands"]) for q in Qs}
    ids = [q["id"] for q in Qs]
    byid = {q["id"]: q for q in Qs}

    def paired(a_, b_, sub=None):
        s = sub or ids
        g = [i for i in s if M[b_][i]["all@12"] and not M[a_][i]["all@12"]]
        l = [i for i in s if M[a_][i]["all@12"] and not M[b_][i]["all@12"]]
        p = E1.exact_mcnemar(len(g), len(l))
        d, lo, hi = E1.paired_bootstrap([float(M[b_][i]["all@12"]) - float(M[a_][i]["all@12"]) for i in s])
        return g, l, p, d, lo, hi, E1.clopper_pearson(len(g), len(g) + len(l))

    # ---- pre-registered decision, mechanically
    g, l, p, d, lo, hi, cp = paired("A", "K")
    g2, l2, p2, *_ = paired("A2", "K2")
    net, net2 = len(g) - len(l), len(g2) - len(l2)
    az = Counter()
    for q in Qs:
        for k, v in q["arms"].items():
            az[k] += v["authz_violations"]
    gviol = {i: sum(ing[i]["graph"]["violations"].values()) for i in ("kag", "kag2")}
    kx = [q["arms"]["kag:K30"]["kag_extra_s"] for q in Qs]
    base_wall = statistics.mean([ing["base"]["wall_s"], ing["base2"]["wall_s"]])
    kag_wall = statistics.mean([ing["kag"]["wall_s"], ing["kag2"]["wall_s"]])
    base_sq = statistics.mean([ing["base"]["sqlite_mb"], ing["base2"]["sqlite_mb"]])
    kag_sq = statistics.mean([ing["kag"]["sqlite_mb"], ing["kag2"]["sqlite_mb"]])
    rss = lambda i: ing[i]["peak_rss_mb_parent"] + ing[i]["peak_rss_mb_children"]  # noqa: E731
    crit = [
        (f"net gain >= {MIN_NET} and gains > losses", net >= MIN_NET and len(g) > len(l), f"gained {len(g)}, lost {len(l)}, net {net:+d}"),
        (f"exact two-sided McNemar p < {ALPHA}", p < ALPHA, f"p = {p:.4f}"),
        (f"regression tolerance: lost <= {MAX_LOST} and lost <= 1/3 of gains", len(l) <= MAX_LOST and len(l) <= MAX_LOST_FRAC_OF_GAINS * len(g), f"lost {len(l)}"),
        (f"replicate ingest pair net >= {REPLICATE_MIN_NET} in the same direction", net2 >= REPLICATE_MIN_NET, f"gained {len(g2)}, lost {len(l2)}, net {net2:+d}, p = {p2:.4f}"),
        ("zero authorization violations (all arms)", sum(az.values()) == 0, f"{sum(az.values())}"),
        ("zero graph provenance violations (both KAG ingests)", sum(gviol.values()) == 0, f"{gviol}"),
        (f"KAG extra latency p50 <= {KAG_P50_MAX}s and p95 <= {KAG_P95_MAX}s", statistics.median(kx) <= KAG_P50_MAX and pct(kx, .95) <= KAG_P95_MAX, f"p50 {statistics.median(kx):.3f}s, p95 {pct(kx,.95):.3f}s"),
        (f"ingest wall overhead <= {INGEST_OVERHEAD_MAX:.0%} vs the mean of two baseline ingests", kag_wall / base_wall - 1 <= INGEST_OVERHEAD_MAX, f"{kag_wall/base_wall-1:+.1%} ({kag_wall:.0f}s vs {base_wall:.0f}s)"),
        (f"SQLite growth <= {SQLITE_GROWTH_MAX:.0%}", kag_sq / base_sq - 1 <= SQLITE_GROWTH_MAX, f"{kag_sq/base_sq-1:+.1%}"),
        (f"peak RSS growth <= {RSS_GROWTH_MAX:.0%}", statistics.mean([rss('kag'), rss('kag2')]) / statistics.mean([rss('base'), rss('base2')]) - 1 <= RSS_GROWTH_MAX,
         f"{statistics.mean([rss('kag'), rss('kag2')]) / statistics.mean([rss('base'), rss('base2')]) - 1:+.1%}"),
    ]
    stat_ok = all(c[1] for c in crit[:4])
    all_ok = all(c[1] for c in crit)
    if all_ok:
        verdict = "CONFIRMED (meets every pre-registered criterion; still not an enablement decision)"
    elif net >= 3 and p >= ALPHA and all(c[1] for c in crit[4:]):
        verdict = "INCONCLUSIVE (practical gain but significance or replication not met)"
    elif net >= 3 and not stat_ok:
        verdict = "NOT CONFIRMED (a statistical, regression or replication criterion failed)"
    else:
        verdict = "NOT SUPPORTED (net gain below 3, or a safety/budget criterion failed)"
    L.append("## Pre-registered decision\n")
    L.append("| criterion | met | observed |\n|---|---|---|")
    for name, ok, obs in crit:
        L.append(f"| {name} | {'yes' if ok else '**no**'} | {obs} |")
    L.append(f"\n**Verdict: {verdict}**\n")
    L.append(f"Primary: all-spans@12 K30 vs A30 on {len(ids)} questions: delta {d:+.3f}, paired-bootstrap 95% CI [{lo:+.3f}, {hi:+.3f}], gain-share Clopper-Pearson CI [{cp[0]:.2f}, {cp[1]:.2f}]. "
             "With n = 72, p < 0.05 needs gained:lost of at least 6:0, 8:1 or 10:2. Non-significance would not show equivalence.\n")

    # ---- arm table
    mets = ["recall@5", "recall@10", "recall@12", "all@12", "mrr", "ndcg@10", "src_precision@12", "top1_gold_doc", "pool_all", "pool_recall"]
    L.append("## Arm metrics (means over all questions; pool_* = fused top-30 candidate recall of the baseline)\n")
    L.append("| arm | " + " | ".join(mets) + " |\n|---|" + "---|" * len(mets))
    for n_, label in (("A", "A30 baseline (ingest 1)"), ("K", "K30 KAG-lite (ingest 1)"), ("A2", "A30 baseline (ingest 2)"), ("K2", "K30 KAG-lite (ingest 2)")):
        vals = []
        for m_ in mets:
            src = POOL if m_.startswith("pool") else M[n_]
            vals.append(f"{sum(float(src[i][m_]) for i in ids)/len(ids):.3f}")
        k_ = sum(1 for i in ids if M[n_][i]["all@12"])
        lo_, hi_ = wilson(k_, len(ids))
        L.append(f"| {label} (all@12 {k_}/{len(ids)}, Wilson [{lo_:.2f}, {hi_:.2f}]) | " + " | ".join(vals) + " |")
    L.append("")

    # ---- other pairs
    L.append("## Paired comparisons (all-spans@12)\n")
    L.append("| comparison | gained | lost | net | raw p | CI(delta) | CI(gain share) |\n|---|---|---|---|---|---|---|")
    for name, a_, b_ in (("**PRIMARY K30 vs A30 (ingest 1)**", "A", "K"), ("replicate K30 vs A30 (ingest 2)", "A2", "K2"),
                          ("control: A30 on KAG index 1 vs base index 1", "A", "Akag"), ("control: base ingest 2 vs base ingest 1", "A", "A2"),
                          ("cross: K30 (ingest 1) vs A30 (ingest 2)", "A2", "K"), ("cross: K30 (ingest 2) vs A30 (ingest 1)", "A", "K2")):
        g_, l_, p_, d_, lo_, hi_, cp_ = paired(a_, b_)
        L.append(f"| {name} | {len(g_)} | {len(l_)} | {len(g_)-len(l_):+d} | {p_:.4f} | {d_:+.3f} [{lo_:+.3f}, {hi_:+.3f}] | " + (f"[{cp_[0]:.2f}, {cp_[1]:.2f}]" if g_ + l_ else "n/a") + " |")
    L.append("")

    # ---- subgroups (descriptive)
    L.append("## Subgroups, K30 vs A30, ingest 1 (descriptive only; cells are small)\n")
    L.append("| group | n | A30 pass | K30 pass | gained | lost | KAG plan active |\n|---|---|---|---|---|---|---|")
    act = {q["id"]: q["arms"]["kag:K30"]["plan_active"] for q in Qs}
    for key in ("style", "phrasing", "category", "type"):
        grp = defaultdict(list)
        for q in Qs:
            grp[q[key]].append(q["id"])
        for v, s in sorted(grp.items()):
            gg = sum(1 for i in s if M["K"][i]["all@12"] and not M["A"][i]["all@12"])
            ll = sum(1 for i in s if M["A"][i]["all@12"] and not M["K"][i]["all@12"])
            L.append(f"| {key}: {v} | {len(s)} | {sum(1 for i in s if M['A'][i]['all@12'])} | {sum(1 for i in s if M['K'][i]['all@12'])} | {gg} | {ll} | {sum(1 for i in s if act[i])}/{len(s)} |")
    sc = [q["id"] for q in Qs if q["same_company_docs"]]
    L.append(f"| same-company distractor present | {len(sc)} | {sum(1 for i in sc if M['A'][i]['all@12'])} | {sum(1 for i in sc if M['K'][i]['all@12'])} | "
             f"{sum(1 for i in sc if M['K'][i]['all@12'] and not M['A'][i]['all@12'])} | {sum(1 for i in sc if M['A'][i]['all@12'] and not M['K'][i]['all@12'])} | {sum(1 for i in sc if act[i])}/{len(sc)} |\n")

    # ---- activation
    L.append("## KAG-lite activation and targeting (K30, ingest 1)\n")
    reasons = Counter((q["arms"]["kag:K30"]["info"] or {}).get("reason", "?") for q in Qs if not act[q["id"]])
    right = [q for q in Qs if act[q["id"]] and set(Path(x).name.lower() for x in q["arms"]["kag:K30"]["plan_docs"] if x) >= set(q["gold_docs"])]
    exact = [q for q in Qs if act[q["id"]] and set(Path(x).name.lower() for x in q["arms"]["kag:K30"]["plan_docs"] if x) == set(q["gold_docs"])]
    L.append(f"- Active on {sum(act.values())}/{len(Qs)}; plan document set contains the gold contract on {len(right)}/{sum(act.values())} and equals it on {len(exact)}.")
    L.append("- Inactive reasons: " + ", ".join(f"{k}: {v}" for k, v in reasons.items()))
    L.append("- Activation by handle style (company name present only in `named` questions and, via the file name, `file` questions): " + ", ".join(
        f"{st}: {sum(1 for q in Qs if q['style']==st and act[q['id']])}/{sum(1 for q in Qs if q['style']==st)}" for st in ("named", "file", "title")))
    L.append("- Plan modes: " + ", ".join(f"{k}: {v}" for k, v in Counter(q["arms"]["kag:K30"]["plan_mode"] for q in Qs).items()) +
             "; clause detected on " + str(sum(1 for q in Qs if q["arms"]["kag:K30"]["plan_clause"])) + " questions.\n")

    # ---- per-question changed outcomes
    def cls(i, arm_key):
        m = POOL[i]
        if M["A"][i]["all@12"]:
            return "success"
        if m["pool_all"]:
            return "ranking miss"
        return "document-level candidate miss" if m["doc_missing_in_pool"] else "chunk-level candidate miss"

    L.append("## Failure analysis of every changed outcome (K30 vs A30, ingest 1)\n")
    L.append("| question | change | style / phrasing / category | A30 failure class | KAG plan | KAG docs = gold doc | clause match | gold chunk in A30 pool | mechanism |\n|---|---|---|---|---|---|---|---|---|")
    from docket.eval.scoring import normalize_text
    changed = [i for i in ids if M["K"][i]["all@12"] != M["A"][i]["all@12"]]
    mech_count = Counter()
    for i in changed:
        q = byid[i]
        k = q["arms"]["kag:K30"]
        direction = "GAIN" if M["K"][i]["all@12"] else "LOSS"
        span, doc = q["gold"][0][0], q["gold"][0][1]
        ns = normalize_text(span)
        pool_c = q["arms"]["base:A30"]["cands"]
        in_pool = any(Path(c["src"]).name.lower() == doc and ns in normalize_text(c["text"]) for c in pool_c)
        in_a12 = any(Path(c["src"]).name.lower() == doc and ns in normalize_text(c["text"]) for c in pool_c[:12])
        gold_ids = {c["id"] for c in k["cands"] if Path(c["src"]).name.lower() == doc and ns in normalize_text(c["text"])}
        clause_hit = bool(gold_ids & set(k["plan_clause_chunk_ids"]))
        docs_ok = set(Path(x).name.lower() for x in k["plan_docs"] if x) == set(q["gold_docs"])
        if direction == "GAIN":
            mech = ("discovery (gold chunk was outside the 30-pool; KAG's scoped search supplied it)" if not in_pool else
                    "ranking (gold chunk was in the pool but outside the top 12; KAG's scoped candidates moved it in)")
        else:
            mech = "displacement (KAG-fused list pushed a baseline gold chunk out of the top 12)"
        mech_count[(direction, mech.split(" ")[0])] += 1
        L.append(f"| {i} | **{direction}** | {q['style']} / {q['phrasing']} / {q['category']} | {cls(i, None) if direction=='GAIN' else 'success (baseline)'} | "
                 f"{k['plan_mode'] if k['plan_active'] else 'inactive: ' + str((k['info'] or {}).get('reason'))} | {'yes' if docs_ok else 'no'} | "
                 f"{('yes (' + str(k['plan_clause']) + ')') if clause_hit else ('detected ' + str(k['plan_clause']) + ', gold chunk not clause-tagged' if k['plan_clause'] else 'no clause detected')} | "
                 f"{'yes' if in_pool else 'no'} | {mech} |")
    L.append("")
    L.append("Mechanism counts: " + ", ".join(f"{d_} {m_}: {n_}" for (d_, m_), n_ in sorted(mech_count.items())) + ". Right document retrieved in the baseline for every question where `top1_gold_doc` is 1: "
             f"{sum(1 for i in ids if M['A'][i]['top1_gold_doc'])}/{len(ids)}; document-level candidate misses in the baseline pool: {sum(1 for i in ids if POOL[i]['doc_missing_in_pool'])}.\n")
    # baseline failure decomposition
    dec = Counter(cls(i, None) for i in ids)
    L.append("## Baseline A30 failure decomposition (all questions)\n")
    L.append("| outcome | n |\n|---|---|")
    for k_, v in dec.items():
        L.append(f"| {k_} | {v} |")
    L.append("")

    # ---- checks
    L.append("## Authorization, provenance and index-variability checks\n")
    L.append("- Non-active/non-current chunks returned, per arm: " + ", ".join(f"{k}: {v}" for k, v in sorted(az.items())))
    for i in ("kag", "kag2"):
        gr = ing[i]["graph"]
        L.append(f"- Graph ({i}): {gr['documents']} documents, {gr['entities']} entities, {gr['entity_edges']} entity edges {gr['entity_edge_kinds']}, {gr['clause_edges']} clause edges, {gr['orphan_entities']} orphans; violations {gr['violations']}")
    tset = lambda q, k: {c["text"] for c in q["arms"][k]["cands"][:12]}  # noqa: E731
    tl = lambda q, k: [c["text"] for c in q["arms"][k]["cands"][:12]]  # noqa: E731
    for name, k1, k2 in (("baseline ingest 2 vs 1", "base2:A30", "base:A30"), ("baseline on KAG index 1 vs base 1", "kag:A30", "base:A30"), ("baseline on KAG index 2 vs base 1", "kag2:A30", "base:A30")):
        L.append(f"- Final-12 equality by chunk text, {name}: same set {sum(1 for q in Qs if tset(q,k1)==tset(q,k2))}/{len(Qs)}, same order {sum(1 for q in Qs if tl(q,k1)==tl(q,k2))}/{len(Qs)}")
    L.append("- Version correctness not applicable (one version per document). Revocation/supersession not exercised.\n")

    # ---- latency / resources
    L.append("## Latency (warm embedding model, per question)\n")
    L.append("| step | p50 | p95 | mean |\n|---|---|---|---|")
    def row(n_, xs):
        L.append(f"| {n_} | {statistics.median(xs):.3f}s | {pct(xs,.95):.3f}s | {statistics.mean(xs):.3f}s |")
    row("A30 production call (base index)", [q["arms"]["base:A30"]["prod_s"] for q in Qs])
    row("A30 production call (base index 2)", [q["arms"]["base2:A30"]["prod_s"] for q in Qs])
    row("K30 total (production call + KAG scoping, KAG index 1)", [q["arms"]["kag:K30"]["retrieval_s"] for q in Qs])
    row("KAG extra only (index 1)", [q["arms"]["kag:K30"]["kag_extra_s"] for q in Qs])
    row("KAG extra only (index 2)", [q["arms"]["kag2:K30"]["kag_extra_s"] for q in Qs])
    L.append("\n## Indexing cost (four independent ingests of the same 200 files)\n")
    L.append("| ingest | wall s | CPU s | embed GPU s | SQLite MB | data dir MB | peak RSS parent / child MB | chunks |\n|---|---|---|---|---|---|---|---|")
    for i in ("base", "base2", "kag", "kag2"):
        r = ing[i]
        L.append(f"| {i} | {r['wall_s']:.0f} | {r['cpu_user_s']+r['cpu_sys_s']:.0f} | {r['embed_s']:.0f} | {r['sqlite_mb']:.1f} | {r['data_dir_mb']:.1f} | {r['peak_rss_mb_parent']:.0f} / {r['peak_rss_mb_children']:.0f} | {r['chunks']} |")
    L.append(f"\nKAG overhead vs mean of the two baseline ingests: wall {kag_wall/base_wall-1:+.1%}, SQLite {kag_sq/base_sq-1:+.1%}. Spread between the two baseline ingests: wall {abs(ing['base']['wall_s']-ing['base2']['wall_s'])/base_wall:.1%}.")
    r = data["resources"]
    L.append(f"\nQuery phase: peak RSS {r['peak_rss_mb']:.0f} MB; VRAM peak {r['vram_peak_gib']:.2f} GiB (embedding model only). Cumulative additional GPU time (Ollama embedding): {C.GpuLedger.total():.0f} s of 3600 s.\n")
    Path(a.md).write_text("\n".join(L))
    if a.json:
        json.dump({"verdict": verdict, "criteria": [(c[0], c[1], c[2]) for c in crit]}, open(a.json, "w"), indent=1)
    print("\n".join(L))


if __name__ == "__main__":
    main()
