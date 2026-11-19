"""E-A1 step 3: metrics, paired statistics and per-query gains/losses from collect + rerank outputs.

  python ea1_report.py --collect collect-dev.json [--llm rerank-llm-dev.json] [--ce rerank-ce-dev.json] --md report.md
Pure analysis (no model calls). Pre-registered rules are in ea1_preregistration.md.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea1_common as C  # noqa: E402

PREFIX_ARMS = ["no_prefix", "file_only", "heading_only", "no_context_line"]
SCORED = ["B:" + v for v in PREFIX_ARMS] + ["C:llm", "D:ce", "E:kag"]  # the 7 pre-registered comparisons
CONTROLS = ["A_repeat (noise)", "B:full_reindexed (control)"]


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else float("nan")


def build_arms(data, llm, ce):
    """arm -> {key: ordered candidate dicts (final cut up to 12)}"""
    arms: dict[str, dict] = defaultdict(dict)
    pools = {}
    for r in data["questions"]:
        key = f"{r['set']}|{r['id']}"
        base = r["arms"]["base"]["cands"]
        pools[key] = base
        arms["A"][key] = base[:12]
        if "base_repeat" in r["arms"]:
            arms["A_repeat (noise)"][key] = r["arms"]["base_repeat"]["cands"][:12]
        for v in data["variants"]:
            if v in r["arms"]:
                name = "B:full_reindexed (control)" if v == "full_reindexed" else f"B:{v}"
                arms[name][key] = r["arms"][v]["cands"][:12]
        for name, res in (("C:llm", llm), ("D:ce", ce)):
            if res and key in res["scores"]:
                sc = res["scores"][key]
                order = sorted(range(len(base)), key=lambda i: -sc[i])  # stable: ties keep fused order
                arms[name][key] = [base[i] for i in order[:12]]
        if "kag" in r["arms"]["base"]:
            arms["E:kag"][key] = r["arms"]["base"]["kag"]["cands"][:12]
    return arms, pools


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", required=True)
    ap.add_argument("--llm")
    ap.add_argument("--ce")
    ap.add_argument("--md", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    data = json.load(open(a.collect))
    llm = json.load(open(a.llm)) if a.llm else None
    ce = json.load(open(a.ce)) if a.ce else None
    Q = {f"{r['set']}|{r['id']}": r for r in data["questions"]}
    arms, pools = build_arms(data, llm, ce)
    L: list[str] = []
    out: dict = {"role": data["role"], "n": len(Q)}

    # metrics per arm per question (only questions present in the arm)
    M: dict[str, dict] = {}
    for name, per in arms.items():
        M[name] = {}
        for k, cands in per.items():
            m = C.question_metrics(Q[k]["spans"], [c["text"] for c in cands])
            m.update(C.source_metrics([c["src"] for c in cands], Q[k]["gold_docs"]))
            M[name][k] = m
    # pool-level (A's 30): candidate generation vs ranking
    pool_m = {k: C.question_metrics(Q[k]["spans"], [c["text"] for c in pools[k]]) for k in Q}

    L.append(f"# E-A1 results ({data['role']} role): {len(Q)} answerable questions\n")
    sets = defaultdict(int)
    for r in Q.values():
        sets[r["set"]] += 1
    L.append("Sets: " + ", ".join(f"{s} ({n})" for s, n in sets.items()) + "\n")

    # --- candidate-generation vs ranking failures (arm A)
    cand_fail = [k for k in Q if not pool_m[k]["pool_all"]]
    rank_fail = [k for k in Q if pool_m[k]["pool_all"] and not M["A"][k]["all@12"]]
    ok = [k for k in Q if M["A"][k]["all@12"]]
    L.append("## Arm A failure decomposition (all-required-spans @12)\n")
    L.append("| outcome | questions | share |\n|---|---|---|")
    n = len(Q)
    L.append(f"| all spans in final 12 | {len(ok)} | {100*len(ok)/n:.1f}% |")
    L.append(f"| **ranking failure** (all spans in the 30-pool, not all in 12): a reranker can fix these | {len(rank_fail)} | {100*len(rank_fail)/n:.1f}% |")
    L.append(f"| **candidate-generation failure** (some span absent from the 30-pool): no reranker can fix | {len(cand_fail)} | {100*len(cand_fail)/n:.1f}% |")
    L.append(f"\nReranker ceiling on this set: at most +{len(rank_fail)} questions.\n")
    out["failures"] = {"ok": len(ok), "ranking": rank_fail, "candidate": cand_fail}

    # --- main table
    metrics = ["recall@5", "recall@10", "recall@12", "any@12", "all@12", "mrr", "ndcg@10", "src_precision@12", "top1_in_gold_doc"]
    L.append("## Results by arm (means over questions; all@12 is the primary endpoint)\n")
    L.append("| arm | n | " + " | ".join(metrics) + " |\n|---|---|" + "---|" * len(metrics))
    for name in ["A", *CONTROLS, *SCORED]:
        if name not in M or not M[name]:
            continue
        ks = list(M[name])
        row = [f"{sum(float(M[name][k][m]) for k in ks)/len(ks):.3f}" for m in metrics]
        L.append(f"| {name} | {len(ks)} | " + " | ".join(row) + " |")
    L.append("")

    # --- paired comparison vs A on primary endpoint
    L.append("## Paired comparison vs A on all-required-spans@12\n")
    L.append("Gained = A fails, arm passes; lost = A passes, arm fails. Raw p is exact two-sided McNemar; Holm is over the 7 pre-registered comparisons only. "
             "CI(delta): paired bootstrap 95% on the pass-rate difference. CI(gain share): Clopper-Pearson 95% on gained/(gained+lost).\n")
    L.append("| arm | gained | lost | net | unchanged | raw p | Holm p | delta | CI(delta) | CI(gain share) | meets net>=3 |\n|---|---|---|---|---|---|---|---|---|---|---|")
    raw, rows, lists = {}, {}, {}
    for name in [*CONTROLS, *SCORED]:
        if name not in M or not M[name]:
            continue
        ks = [k for k in M[name] if k in M["A"]]
        g = [k for k in ks if M[name][k]["all@12"] and not M["A"][k]["all@12"]]
        l = [k for k in ks if M["A"][k]["all@12"] and not M[name][k]["all@12"]]
        p = C.exact_mcnemar(len(g), len(l))
        deltas = [float(M[name][k]["all@12"]) - float(M["A"][k]["all@12"]) for k in ks]
        d, lo, hi = C.paired_bootstrap(deltas)
        cp = C.clopper_pearson(len(g), len(g) + len(l))
        rows[name] = (len(g), len(l), len(ks) - len(g) - len(l), p, d, lo, hi, cp)
        lists[name] = (g, l)
        if name in SCORED:
            raw[name] = p
    adj = C.holm(raw) if raw else {}
    for name, (g, l, u, p, d, lo, hi, cp) in rows.items():
        hp = f"{adj[name]:.4f}" if name in adj else "n/a (control)"
        ci2 = f"[{cp[0]:.2f}, {cp[1]:.2f}]" if g + l else "n/a"
        L.append(f"| {name} | {g} | {l} | {g-l:+d} | {u} | {p:.4f} | {hp} | {d:+.3f} | [{lo:+.3f}, {hi:+.3f}] | {ci2} | {'yes' if g-l>=3 else 'no'} |")
    L.append("")
    out["paired"] = {k: {"gained": v[0], "lost": v[1], "p": v[3], "holm": adj.get(k)} for k, v in rows.items()}

    # --- per set net change
    L.append("## Net change vs A by question set (all@12: gained / lost)\n")
    names = [n for n in rows]
    L.append("| set | n | " + " | ".join(names) + " |\n|---|---|" + "---|" * len(names))
    for s in sets:
        cells = []
        for nm in names:
            g, l = lists[nm]
            cells.append(f"{sum(1 for k in g if Q[k]['set']==s)} / {sum(1 for k in l if Q[k]['set']==s)}")
        L.append(f"| {s} | {sets[s]} | " + " | ".join(cells) + " |")
    L.append("")

    # --- by question type
    types = sorted({r["type"] for r in Q.values()})
    L.append("## Net change vs A by question type (all@12: gained / lost)\n")
    L.append("| type | n | " + " | ".join(names) + " |\n|---|---|" + "---|" * len(names))
    for t in types:
        cells = []
        for nm in names:
            g, l = lists[nm]
            cells.append(f"{sum(1 for k in g if Q[k]['type']==t)} / {sum(1 for k in l if Q[k]['type']==t)}")
        L.append(f"| {t} | {sum(1 for r in Q.values() if r['type']==t)} | " + " | ".join(cells) + " |")
    L.append("")

    # --- where A's ranking failures sit in the 30-pool (how deep the missing evidence is)
    from docket.eval.scoring import normalize_text
    depth = []
    for k in rank_fail:
        hay = [normalize_text(c["text"]) for c in pools[k]]
        worst = 0
        for sp in Q[k]["spans"]:
            ns = normalize_text(sp)
            pos = next((i for i, h in enumerate(hay) if ns in h), None)
            worst = max(worst, (pos or 0) + 1)
        depth.append(worst)
    if depth:
        L.append(f"## Depth of A ranking failures\n\nFor the {len(depth)} ranking failures, the deepest required span first appears at pool position (1-based) median {statistics.median(depth):.0f}, range {min(depth)} to {max(depth)}; {sum(1 for d in depth if d<=15)} are within positions 13 to 15.\n")

    # --- ranking vs candidate-generation for rerankers/prefix
    L.append("## What each arm fixed (A ranking failures only) and what it broke\n")
    rf = set(rank_fail)
    L.append("| arm | ranking failures fixed | of | breaks (A pass, arm fail) | candidate-generation failures changed |\n|---|---|---|---|---|")
    for nm in names:
        g, l = lists[nm]
        L.append(f"| {nm} | {len(rf & set(g))} | {len(rf)} | {len(l)} | {len(set(cand_fail) & set(g))} gained |")
    L.append("")

    # --- scope / identity checks
    L.append("## Scope and citation-identity checks\n")
    pool_ids = {k: {c['id'] for c in pools[k]} for k in Q}
    for nm in ("C:llm", "D:ce"):
        if nm in arms:
            bad = [k for k, cs in arms[nm].items() if not {c["id"] for c in cs} <= pool_ids[k]]
            textdiff = [k for k, cs in arms[nm].items() for c in cs
                        if c["text"] != next(p["text"] for p in pools[k] if p["id"] == c["id"])]
            L.append(f"- {nm}: ids outside A's authorized 30-pool: {len(bad)}; chunk text differing from A's: {len(textdiff)}")
    if "E:kag" in arms:
        extra = sum(1 for k, cs in arms["E:kag"].items() for c in cs if c["id"] not in pool_ids[k])
        active = sum(1 for r in data["questions"] if (r["arms"]["base"].get("kag", {}).get("info") or {}).get("mode") not in (None, "none"))
        changed = sum(1 for k in arms["E:kag"] if [c["id"] for c in arms["E:kag"][k]] != [c["id"] for c in arms["A"][k]])
        L.append(f"- E:kag: KAG plan active on {active}/{len(Q)} questions; final-12 changed on {changed}; chunks not in A's 30-pool (from scoped search inside authorized versions): {extra}")
    eq = [r["arms"]["base"].get("prod12_same_set") for r in data["questions"]]
    eqo = [r["arms"]["base"].get("prod12_equals_prefix") for r in data["questions"]]
    L.append(f"- Production call `hybrid_search(top_k=12, pool_k=30)` vs first 12 of the top-30 call: identical order on {sum(bool(x) for x in eqo)}/{len(eqo)}, identical set on {sum(bool(x) for x in eq)}/{len(eq)} (differences are retrieval nondeterminism between calls; see A_repeat).")
    L.append("- The sources are scoped to the scratch corpus; no revoked or non-current versions exist in these corpora, so this experiment cannot exercise revocation (covered by existing tests, not by E-A1).\n")

    # --- per-query gains and losses
    L.append("## Per-query gains and losses (all@12)\n")
    for nm in names:
        g, l = lists[nm]
        L.append(f"**{nm}** gained {len(g)}: " + (", ".join(g) if g else "none"))
        L.append(f"lost {len(l)}: " + (", ".join(l) if l else "none") + "\n")

    # --- latency and resources
    L.append("## Latency and resources\n")
    L.append("| item | p50 | p95 | mean | note |\n|---|---|---|---|---|")
    rs = [r["arms"]["base"]["retrieval_s"] for r in data["questions"]]
    L.append(f"| hybrid retrieval (embed + FTS + vector + RRF, pool 30) | {statistics.median(rs):.3f}s | {pct(rs,.95):.3f}s | {statistics.mean(rs):.3f}s | warm embedding model |")
    ks = [r["arms"]["base"]["kag"]["kag_s"] for r in data["questions"] if "kag" in r["arms"]["base"]]
    if ks:
        L.append(f"| KAG-lite scoping (extra) | {statistics.median(ks):.3f}s | {pct(ks,.95):.3f}s | {statistics.mean(ks):.3f}s | includes plan + one extra scoped search when active |")
    for nm, res in (("C: qwen3 LLM rerank, 30 chunks", llm), ("D: cross-encoder rerank, 30 chunks", ce)):
        if res:
            xs = list(res["latency"].values())
            extra = f"load {res['load_s']:.1f}s"
            if res["mode"] == "llm":
                extra += f"; VRAM peak {res['vram_peak_bytes']/2**30:.2f} GiB (base {res['vram_base_bytes']/2**30:.2f})"
            else:
                extra += f"; CPU fp32 batch {res['config']['batch']} maxlen {res['config']['max_length']}; peak RSS {res['peak_rss_mb']:.0f} MB; weights {res['download_bytes']/2**20:.0f} MiB"
            L.append(f"| {nm} | {statistics.median(xs):.2f}s | {pct(xs,.95):.2f}s | {statistics.mean(xs):.2f}s | {extra} |")
    L.append("")
    if ce:
        L.append(f"Cross-encoder: {ce['model']} @ {ce['revision']}, {ce['license']}, torch {ce['config']['torch']}, transformers {ce['config']['transformers']}, {ce['config']['threads']} CPU threads.\n")
    if llm:
        L.append(f"LLM reranker config: {json.dumps(llm['config'])}. Ollama at start:\n```\n{llm['ollama_ps_at_start']}\n```\n")

    # --- noise floor
    if "A_repeat (noise)" in rows:
        g, l, *_ = rows["A_repeat (noise)"]
        L.append(f"## Noise floor\n\nTwo independent retrieval calls on the same index differ on {g+l} questions on the primary endpoint (gained {g}, lost {l}). "
                 "Differences of that size between arms are retrieval nondeterminism, not method effects.\n")

    Path(a.md).write_text("\n".join(L))
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)
    print("\n".join(L[:60]))


if __name__ == "__main__":
    main()
