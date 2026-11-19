"""E-A4 report (FROZEN at pre-registration): evaluates ea4_preregistration.md mechanically, then diagnostics.

  python ea4_report.py --collect collect.json --ingest-dir ~/docket-ea4/out --manifest ea4_manifest.json --md ea4_results_full.md
Pure analysis, no model calls. Backend venv python, PYTHONPATH=<repo>/backend/src.
Thresholds below are copied from the pre-registration and must not be edited after the run.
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
import ea4_common as C  # noqa: E402
import ea4_stats as S  # noqa: E402

# ---- pre-registered constants -------------------------------------------------------------
ALPHA = 0.05
PRACTICAL_PP, PRACTICAL_MIN_Q = 0.03, 6          # net gain >= max(6 questions, 3% of N)
LOSS_ABS, LOSS_FRAC, LOSS_VS_GAINS = 0.02, 0.0, 1 / 3  # losses <= max(3, 2% of N) and <= gains/3
REPL_PP, REPL_MIN_Q = 0.015, 3                   # replicate ingest pair: net >= max(3, 1.5% of N)
HARM_MIN_Q = 4                                   # harm: losses - gains >= max(4, 2% of N), or exact p < alpha with losses > gains
GUARD_MIN_N, GUARD_MAX_NET_LOSS, GUARD_MAX_LOST = 20, 1, 3
GUARD_CAT_MIN_N, GUARD_CAT_MAX_NET_LOSS = 15, 2
INACTIVE_MAX_ABS_NET = 1
KAG_P50_MAX, KAG_P95_MAX, INGEST_OVERHEAD_MAX, SQLITE_GROWTH_MAX, RSS_GROWTH_MAX = 0.10, 0.25, 0.15, 0.15, 0.20
# ---------------------------------------------------------------------------------------------


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def wilson(k, n, z=1.96):
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", required=True)
    ap.add_argument("--ingest-dir", required=True)
    ap.add_argument("--manifest", default=str(C.MANIFEST))
    ap.add_argument("--md", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    data = json.load(open(a.collect))
    ing = {i: json.load(open(Path(a.ingest_dir) / f"ingest-{i}.json")) for i in ("base", "kag", "base2", "kag2")}
    man = json.load(open(a.manifest))
    Qs = data["questions"]
    N = len(Qs)
    for q in Qs:
        q.setdefault("contract", Path(q["gold_docs"][0]).stem)
    ids = [q["id"] for q in Qs]
    byid = {q["id"]: q for q in Qs}
    L: list[str] = [f"# E-A4 results: powered independent CUAD confirmation ({N} questions, {len({q['contract'] for q in Qs})} contracts)\n",
                    f"Manifest git {man.get('built_from_git')}; library tree sha256 {str(man.get('library_tree_sha256'))[:16]}...; label provenance: {man.get('label_provenance')}.\n"]

    ARM = {"A": "base:A30", "K": "kag:K30", "A2": "base2:A30", "K2": "kag2:K30", "Akag": "kag:A30"}
    M = {n: {q["id"]: C.metrics([tuple(g) for g in q["gold"]], q["arms"][k]["cands"][:12]) for q in Qs} for n, k in ARM.items()}
    POOL = {q["id"]: C.metrics([tuple(g) for g in q["gold"]], q["arms"]["base:A30"]["cands"]) for q in Qs}
    P = lambda n_, i: bool(M[n_][i]["all@12"])  # noqa: E731

    def gl(a_, b_, sub=None):
        s = sub if sub is not None else ids
        return ([i for i in s if P(b_, i) and not P(a_, i)], [i for i in s if P(a_, i) and not P(b_, i)])

    def nets_by_contract(g_, l_, sub=None):
        d = defaultdict(int)
        for i in (sub if sub is not None else ids):
            d[byid[i]["contract"]] += 0
        for i in g_:
            d[byid[i]["contract"]] += 1
        for i in l_:
            d[byid[i]["contract"]] -= 1
        return d

    g, l = gl("A", "K")
    b_, c_ = len(g), len(l)
    net = b_ - c_
    dlt = net / N
    p_q, p_mid, p_asym = S.exact_mcnemar(b_, c_), S.midp_mcnemar(b_, c_), S.asymptotic_mcnemar(b_, c_)
    cn = nets_by_contract(g, l)
    p_c = S.clustered_signflip_p(list(cn.values()))
    cp = S.clopper_pearson(b_, b_ + c_)
    tg = S.tango_interval(b_, c_, N)
    pb = S.percentile_bootstrap([(1.0 if i in g else -1.0 if i in l else 0.0) for i in ids])
    cb = S.cluster_bootstrap({k_: [(1.0 if i in g else -1.0 if i in l else 0.0) for i in ids if byid[i]["contract"] == k_] for k_ in cn})
    g2, l2 = gl("A2", "K2")
    net2 = len(g2) - len(l2)

    # ---- subgroups
    act = {q["id"]: q["arms"]["kag:K30"]["plan_active"] for q in Qs}
    groups: dict[str, list[str]] = {}
    for key in ("style", "format", "tier", "category", "phrasing"):
        for v in sorted({str(q.get(key)) for q in Qs}):
            groups[f"{key}={v}"] = [q["id"] for q in Qs if str(q.get(key)) == v]
    for key in ("similar_clause_elsewhere", "sibling_same_category", "sibling_conflicting_value", "entity_mentioned_in_other_docs"):
        groups[f"{key}=True"] = [q["id"] for q in Qs if q.get(key)]
    groups["family(same-company doc present)=True"] = [q["id"] for q in Qs if q.get("same_company_docs")]
    groups["kag_plan_active=False"] = [i for i in ids if not act[i]]
    groups["kag_plan_active=True"] = [i for i in ids if act[i]]
    guard_fail = []
    for name, s in groups.items():
        gg, ll = gl("A", "K", s)
        is_cat = name.startswith("category=")
        if name.startswith("kag_plan_active=False"):
            if abs(len(gg) - len(ll)) > INACTIVE_MAX_ABS_NET:
                guard_fail.append(f"{name}: net {len(gg)-len(ll):+d} with the plan inactive")
        elif len(s) >= (GUARD_CAT_MIN_N if is_cat else GUARD_MIN_N) and not name.startswith("kag_plan_active=True"):
            if is_cat:
                if len(ll) - len(gg) > GUARD_CAT_MAX_NET_LOSS:
                    guard_fail.append(f"{name}: lost {len(ll)}, gained {len(gg)}")
            elif len(ll) - len(gg) > GUARD_MAX_NET_LOSS or len(ll) > GUARD_MAX_LOST:
                guard_fail.append(f"{name}: lost {len(ll)}, gained {len(gg)}")
    t1 = [i for i in ids if byid[i].get("tier", 1) == 1]
    g_t1, l_t1 = gl("A", "K", t1)

    az = Counter()
    for q in Qs:
        for k, v in q["arms"].items():
            az[k] += v["authz_violations"]
    gviol = {i: sum(ing[i]["graph"]["violations"].values()) for i in ("kag", "kag2")}
    kx = [q["arms"]["kag:K30"]["kag_extra_s"] for q in Qs]
    w = lambda i, k: ing[i][k]  # noqa: E731
    base_wall, kag_wall = statistics.mean([w("base", "wall_s"), w("base2", "wall_s")]), statistics.mean([w("kag", "wall_s"), w("kag2", "wall_s")])
    base_sq, kag_sq = statistics.mean([w("base", "sqlite_mb"), w("base2", "sqlite_mb")]), statistics.mean([w("kag", "sqlite_mb"), w("kag2", "sqlite_mb")])
    rss = lambda i: ing[i]["peak_rss_mb_parent"] + ing[i]["peak_rss_mb_children"]  # noqa: E731
    rss_g = statistics.mean([rss("kag"), rss("kag2")]) / statistics.mean([rss("base"), rss("base2")]) - 1
    need_net = max(PRACTICAL_MIN_Q, math.ceil(PRACTICAL_PP * N))
    max_loss = max(3, math.floor(LOSS_ABS * N))
    need_rep = max(REPL_MIN_Q, math.ceil(REPL_PP * N))
    crit = [
        ("C1 question-level exact McNemar p < 0.05 with gains > losses", p_q < ALPHA and b_ > c_, f"gained {b_}, lost {c_}, p = {p_q:.4f}"),
        ("C2 contract-clustered exact sign-flip p < 0.05", p_c < ALPHA and b_ > c_, f"p = {p_c:.4f} over {sum(1 for v in cn.values() if v)} contracts with a net change"),
        (f"C3 practical benefit: net >= max(6, 3% of N) = {need_net}", net >= need_net, f"net {net:+d} ({dlt:+.1%})"),
        (f"C4 regression tolerance: losses <= {max_loss} and <= one third of gains", c_ <= max_loss and c_ <= b_ * LOSS_VS_GAINS, f"lost {c_}"),
        (f"C5 replicate ingest pair net >= {need_rep}", net2 >= need_rep, f"gained {len(g2)}, lost {len(l2)}, net {net2:+d}"),
        ("C6 subgroup guard (no material regression in a user-important subgroup)", not guard_fail, "; ".join(guard_fail) or "no subgroup breached"),
        ("C7 Tier-1-only sensitivity: gains > losses", len(g_t1) > len(l_t1), f"Tier-1 questions {len(t1)}: gained {len(g_t1)}, lost {len(l_t1)}"),
        ("C8 zero authorization violations and zero graph-provenance violations", sum(az.values()) == 0 and sum(gviol.values()) == 0, f"authz {sum(az.values())}, graph {gviol}"),
        (f"C9 KAG extra latency p50 <= {KAG_P50_MAX}s and p95 <= {KAG_P95_MAX}s", statistics.median(kx) <= KAG_P50_MAX and pct(kx, .95) <= KAG_P95_MAX, f"p50 {statistics.median(kx):.3f}s, p95 {pct(kx,.95):.3f}s"),
        (f"C10 ingest wall overhead <= {INGEST_OVERHEAD_MAX:.0%}, SQLite growth <= {SQLITE_GROWTH_MAX:.0%}, peak RSS growth <= {RSS_GROWTH_MAX:.0%}",
         kag_wall / base_wall - 1 <= INGEST_OVERHEAD_MAX and kag_sq / base_sq - 1 <= SQLITE_GROWTH_MAX and rss_g <= RSS_GROWTH_MAX,
         f"wall {kag_wall/base_wall-1:+.1%}, SQLite {kag_sq/base_sq-1:+.1%}, RSS {rss_g:+.1%}"),
    ]
    benefit_stat = all(c[1] for c in crit[:3])
    harm = (c_ - b_ >= max(HARM_MIN_Q, math.ceil(LOSS_ABS * N))) or (p_q < ALPHA and c_ > b_)
    if all(c[1] for c in crit):
        verdict = "CONFIRMED BENEFIT (meets every pre-registered criterion; this is not an enablement decision)"
    elif harm:
        verdict = "HARM (KAG-lite loses material evidence relative to the baseline)"
    elif benefit_stat and not all(c[1] for c in crit[3:]):
        verdict = "NOT CONFIRMED: aggregate benefit with a regression, subgroup, replication, safety or budget failure"
    elif tg[1] < PRACTICAL_PP:
        verdict = f"NO MEANINGFUL BENEFIT (the whole 95% score interval, upper bound {tg[1]:+.3f}, is below the practical threshold +{PRACTICAL_PP:.2f})"
    else:
        verdict = "INCONCLUSIVE (neither a confirmed practical benefit nor evidence of no meaningful benefit)"
    L.append("## Pre-registered decision\n")
    L.append("| criterion | met | observed |\n|---|---|---|")
    for n_, ok, obs in crit:
        L.append(f"| {n_} | {'yes' if ok else '**no**'} | {obs} |")
    L.append(f"\n**Verdict: {verdict}**\n")
    L.append("Interval policy: exact McNemar p and the Clopper-Pearson interval for the gain share decide significance (they agree: the gain-share interval excludes 0.5 iff p < 0.05). "
             "The Tango score interval and both bootstraps are reported for the size of the effect; they are asymptotic and can be anti-conservative when gains + losses is small.\n")
    L.append("| quantity | value |\n|---|---|")
    L.append(f"| paired difference d (K30 - A30, all-spans@12) | {dlt:+.4f} ({net:+d} of {N}) |")
    L.append(f"| exact two-sided McNemar p | {p_q:.4f} (mid-p {p_mid:.4f}, asymptotic McNemar {p_asym:.4f}) |")
    L.append(f"| contract-clustered exact sign-flip p | {p_c:.4f} |")
    L.append(f"| Clopper-Pearson 95% CI, gain share b/(b+c) | [{cp[0]:.3f}, {cp[1]:.3f}] |")
    L.append(f"| Tango score 95% CI, d | [{tg[0]:+.4f}, {tg[1]:+.4f}] |")
    L.append(f"| percentile bootstrap 95% CI, d (question level) | [{pb[0]:+.4f}, {pb[1]:+.4f}] |")
    L.append(f"| contract-clustered bootstrap 95% CI, d (sensitivity) | [{cb[0]:+.4f}, {cb[1]:+.4f}] |\n")

    # ---- arms
    mets = ["recall@5", "recall@10", "recall@12", "all@12", "mrr", "ndcg@10", "src_precision@12", "top1_gold_doc", "pool_all", "pool_recall"]
    L.append("## Arm metrics (means over all questions; pool_* = baseline fused top-30 candidate recall)\n")
    L.append("| arm | " + " | ".join(mets) + " |\n|---|" + "---|" * len(mets))
    for n_, lab in (("A", "A30 baseline (ingest 1)"), ("K", "K30 KAG-lite (ingest 1)"), ("A2", "A30 baseline (ingest 2)"), ("K2", "K30 KAG-lite (ingest 2)")):
        k_ = sum(1 for i in ids if P(n_, i))
        lo, hi = wilson(k_, N)
        L.append(f"| {lab} (all@12 {k_}/{N}, Wilson [{lo:.2f}, {hi:.2f}]) | " + " | ".join(
            f"{sum(float((POOL if m_.startswith('pool') else M[n_])[i][m_]) for i in ids)/N:.3f}" for m_ in mets) + " |")
    L.append("")
    L.append("## Paired comparisons (all-spans@12)\n")
    L.append("| comparison | gained | lost | net | exact p |\n|---|---|---|---|---|")
    for name, x, y in (("**PRIMARY K30 vs A30 (ingest 1)**", "A", "K"), ("replicate K30 vs A30 (ingest 2)", "A2", "K2"), ("control: baseline on KAG index vs base index", "A", "Akag"),
                       ("control: baseline ingest 2 vs 1", "A", "A2"), ("cross: K30 (ingest 1) vs A30 (ingest 2)", "A2", "K"), ("cross: K30 (ingest 2) vs A30 (ingest 1)", "A", "K2")):
        gg, ll = gl(x, y)
        L.append(f"| {name} | {len(gg)} | {len(ll)} | {len(gg)-len(ll):+d} | {S.exact_mcnemar(len(gg), len(ll)):.4f} |")
    L.append("")

    # ---- subgroup table
    L.append("## Subgroups, K30 vs A30, ingest 1 (guarded subgroups have n >= 20; categories n >= 15)\n")
    L.append("| group | n | A30 pass | K30 pass | gained | lost | plan active |\n|---|---|---|---|---|---|---|")
    for name, s in groups.items():
        if not s:
            continue
        gg, ll = gl("A", "K", s)
        L.append(f"| {name} | {len(s)} | {sum(1 for i in s if P('A', i))} | {sum(1 for i in s if P('K', i))} | {len(gg)} | {len(ll)} | {sum(1 for i in s if act[i])}/{len(s)} |")
    L.append("")
    L.append("## KAG-lite activation by query type (K30, ingest 1)\n")
    reasons = Counter((q["arms"]["kag:K30"]["info"] or {}).get("reason", "?") for q in Qs if not act[q["id"]])
    L.append("| style | n | active | plan = gold document |\n|---|---|---|---|")
    for st in sorted({q["style"] for q in Qs}):
        qs_ = [q for q in Qs if q["style"] == st]
        ok_ = sum(1 for q in qs_ if act[q["id"]] and {Path(x).name.lower() for x in q["arms"]["kag:K30"]["plan_docs"] if x} == set(q["gold_docs"]))
        L.append(f"| {st} | {len(qs_)} | {sum(1 for q in qs_ if act[q['id']])} | {ok_} |")
    L.append("\nInactive reasons: " + ", ".join(f"{k}: {v}" for k, v in reasons.items()) + ". Plan modes: " + ", ".join(f"{k}: {v}" for k, v in Counter(q['arms']['kag:K30']['plan_mode'] for q in Qs).items()) + ".\n")

    # ---- failure decomposition and changed outcomes
    def cls(i):
        m = POOL[i]
        if P("A", i):
            return "success"
        if m["pool_all"]:
            return "ranking miss"
        return "document-level candidate miss" if m["doc_missing_in_pool"] else "chunk-level candidate miss"

    dec = Counter(cls(i) for i in ids)
    L.append("## Baseline A30 failure decomposition\n")
    L.append("| outcome | n |\n|---|---|")
    for k_, v in dec.items():
        L.append(f"| {k_} | {v} |")
    L.append("")
    L.append("## Every changed outcome (K30 vs A30, ingest 1)\n")
    L.append("| question | change | style / format / tier / category | baseline class | plan | plan docs = gold | clause match | gold chunk in A30 pool | mechanism |\n|---|---|---|---|---|---|---|---|---|")
    from docket.eval.scoring import normalize_text
    for i in [i for i in ids if P("K", i) != P("A", i)]:
        q = byid[i]
        k = q["arms"]["kag:K30"]
        direction = "GAIN" if P("K", i) else "LOSS"
        span, doc = q["gold"][0][0], q["gold"][0][1]
        ns = normalize_text(span)
        pool_c = q["arms"]["base:A30"]["cands"]
        in_pool = any(Path(c["src"]).name.lower() == doc and ns in normalize_text(c["text"]) for c in pool_c)
        gold_ids = {c["id"] for c in k["cands"] if Path(c["src"]).name.lower() == doc and ns in normalize_text(c["text"])}
        mech = (("discovery (gold chunk outside the 30-pool)" if not in_pool else "ranking (gold chunk in the pool, outside the top 12)")
                if direction == "GAIN" else "displacement (a baseline gold chunk left the top 12)")
        L.append(f"| {i} | **{direction}** | {q['style']} / {q.get('format','?')} / {q.get('tier','?')} / {q['category']} | {cls(i) if direction=='GAIN' else 'success'} | "
                 f"{k['plan_mode'] if k['plan_active'] else 'inactive'} | {'yes' if {Path(x).name.lower() for x in k['plan_docs'] if x} == set(q['gold_docs']) else 'no'} | "
                 f"{'yes' if gold_ids & set(k['plan_clause_chunk_ids']) else ('detected ' + str(k['plan_clause']) if k['plan_clause'] else 'none')} | {'yes' if in_pool else 'no'} | {mech} |")
    L.append("")

    # ---- checks
    L.append("## Authorization, provenance and variability\n")
    L.append("- Non-active/non-current chunks returned per arm: " + ", ".join(f"{k}: {v}" for k, v in sorted(az.items())))
    for i in ("kag", "kag2"):
        gr = ing[i]["graph"]
        L.append(f"- Graph ({i}): {gr['documents']} documents, {gr['entities']} entities, {gr['entity_edges']} entity edges {gr['entity_edge_kinds']}, {gr['clause_edges']} clause edges, {gr['orphan_entities']} orphans; violations {gr['violations']}")
    tset = lambda q, k: {c["text"] for c in q["arms"][k]["cands"][:12]}  # noqa: E731
    for name, k1, k2 in (("baseline ingest 2 vs 1", "base2:A30", "base:A30"), ("baseline on KAG index vs base 1", "kag:A30", "base:A30")):
        L.append(f"- Final-12 same chunk-text set, {name}: {sum(1 for q in Qs if tset(q,k1)==tset(q,k2))}/{N}")
    L.append("- Version correctness: not applicable (one version per document); revocation and supersession were not exercised.\n")
    L.append("## Latency and indexing cost\n")
    L.append("| step | p50 | p95 | mean |\n|---|---|---|---|")
    for n_, xs in (("A30 production call", [q["arms"]["base:A30"]["prod_s"] for q in Qs]), ("K30 total", [q["arms"]["kag:K30"]["retrieval_s"] for q in Qs]), ("KAG extra", kx)):
        L.append(f"| {n_} | {statistics.median(xs):.3f}s | {pct(xs,.95):.3f}s | {statistics.mean(xs):.3f}s |")
    L.append("\n| ingest | wall s | CPU s | embed GPU s | SQLite MB | data dir MB | peak RSS parent / child MB | chunks |\n|---|---|---|---|---|---|---|---|")
    for i in ("base", "base2", "kag", "kag2"):
        r = ing[i]
        L.append(f"| {i} | {r['wall_s']:.0f} | {r['cpu_user_s']+r['cpu_sys_s']:.0f} | {r['embed_s']:.0f} | {r['sqlite_mb']:.1f} | {r['data_dir_mb']:.1f} | {r['peak_rss_mb_parent']:.0f} / {r['peak_rss_mb_children']:.0f} | {r['chunks']} |")
    L.append(f"\nKAG overhead vs mean of baseline ingests: wall {kag_wall/base_wall-1:+.1%}, SQLite {kag_sq/base_sq-1:+.1%}, RSS {rss_g:+.1%}. Baseline ingest-to-ingest wall spread {abs(w('base','wall_s')-w('base2','wall_s'))/base_wall:.1%}. Cumulative GPU (Ollama embedding) {C.GpuLedger.total():.0f} s of 3600 s.\n")
    L.append("## Limits that always apply\n\nRetrieval of CUAD-annotated evidence is not answer accuracy; no generation, no human correctness labels, no real-document test. "
             "A significant aggregate result must not hide a subgroup regression (criterion C6) and would not by itself justify any production change.\n")
    Path(a.md).write_text("\n".join(L))
    if a.json:
        json.dump({"verdict": verdict, "criteria": crit, "p_q": p_q, "p_c": p_c}, open(a.json, "w"), indent=1, default=str)
    print("\n".join(L))


if __name__ == "__main__":
    main()
