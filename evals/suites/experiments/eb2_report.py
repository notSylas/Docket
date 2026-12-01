"""E-B2 report generator (frozen with the pre-registration). Reads collect output for a set and writes results markdown + per-question CSV.

  python eb2_report.py --set dev|conf --collect ~/docket-eb2/out/<set>.json --out-md eb2_results_<set>.md --out-csv eb2_per_question_<set>.csv
Correctness is document-aware: a chunk is evidence only if its source file is a gold document of the question AND it contains the gold span.
Chunks from another contract with similar text never count."""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea4_stats as S  # noqa: E402

ARMS = ("A", "B", "C")
ENTITY_FREE = {"para_title", "partial_title", "title_year", "date_only", "company_unnamed_dated", "title_only"}


def base(n: str) -> str:
    return Path(n).name.lower()


def metrics(q: dict, cands: list[dict], arm_final: int = 12) -> dict:
    from docket.eval.scoring import normalize_text

    gd = {base(d) for d in q["gold_docs"]}
    ng = [normalize_text(s) for s, _ in q["gold"]]
    hay = [normalize_text(c["text"]) for c in cands]
    srcs = [base(c["src"]) for c in cands]

    def cov(k):
        return [any(srcs[i] in gd and s in hay[i] for i in range(min(k, len(cands)))) for s in ng]

    top = srcs[:12]
    first = next((i for i in range(len(cands)) if srcs[i] in gd and any(s in hay[i] for s in ng)), None)
    return {"all12": all(cov(12)), "recall5": sum(cov(5)) / len(ng), "recall12": sum(cov(12)) / len(ng), "pool_all": all(cov(len(cands))),
            "top1_doc": bool(srcs and srcs[0] in gd), "gold_doc_in12": any(s in gd for s in top), "mrr": 1 / (first + 1) if first is not None else 0.0,
            "src_prec12": (sum(1 for s in top if s in gd) / len(top)) if top else 0.0}


def route_outcome(q: dict, route: dict) -> str:
    if not route["active"]:
        return "inactive"
    gd = {base(d) for d in q["gold_docs"]}
    names = {base(n) for n in route["names"]}
    if q.get("style") == "filename" and q.get("named_file") and q.get("duplicate_control"):
        return "correct" if base(q["named_file"]) in names else ("wrong" if not names & gd else "correct-other-copy")
    return "correct" if names & gd else "wrong"


def build_rows(data: dict) -> list[dict]:
    rows = []
    for q in data["questions"]:
        r = q["res"]
        gd = {base(d) for d in q["gold_docs"]}
        row = {"id": q["id"], "contract": q.get("contract") or base(q["gold_docs"][0]), "style": q["style"], "phrasing": q["phrasing"],
               "category": q["category"], "format": q.get("format", ""), "dup": bool(q.get("duplicate_control")), "tier": q.get("tier", ""),
               "route_active": r["route"]["active"], "route_outcome": route_outcome(q, r["route"]), "route_score": round(r["route"]["score"], 3),
               "route_reason": r["route"]["reason"], "clause": r["clause"] or "", "route_time_s": r["route"]["time_s"],
               "route_signals": "+".join(sorted({k for v in r["route"]["signals"].values() for k in v}))}
        fin = {}
        for a in ARMS:
            cands = r[a]["pool"]
            m = metrics(q, cands)
            for k, v in m.items():
                row[f"{a}_{k}"] = v
            row[f"{a}_time_s"] = r[a]["time_s"]
            fin[a] = [c["id"] for c in cands[:12]]
            if a != "A":
                row[f"{a}_extra_s"] = r[a]["extra_s"]
                row[f"{a}_scoped_n"] = r[a]["scoped_n"]
        srcA = {c["id"]: base(c["src"]) for c in r["A"]["pool"][:12]}
        for a in ("B", "C"):
            srcs = {c["id"]: base(c["src"]) for c in r[a]["pool"][:12]}
            promoted = [i for i in fin[a] if i not in set(fin["A"])]
            row[f"{a}_promoted"] = len(promoted)
            row[f"{a}_promoted_wrong_doc"] = sum(1 for i in promoted if srcs[i] not in gd)
            row[f"{a}_wdp_event"] = bool(row["route_outcome"] == "wrong" and row[f"{a}_promoted_wrong_doc"] > 0)
            row[f"{a}_gold_doc_chunks_displaced"] = sum(1 for i in fin["A"] if srcA[i] in gd and i not in set(fin[a]))
        row["authz_violations"] = 0
        rows.append(row)
    return rows


def paired(rows, a, b, key="all12", sub=None):
    rs = [r for r in rows if sub is None or sub(r)]
    g = [r for r in rs if not r[f"{a}_{key}"] and r[f"{b}_{key}"]]
    l = [r for r in rs if r[f"{a}_{key}"] and not r[f"{b}_{key}"]]
    nets = defaultdict(int)
    for r in g:
        nets[r["contract"]] += 1
    for r in l:
        nets[r["contract"]] -= 1
    cl = defaultdict(list)
    for r in rs:
        cl[r["contract"]].append(int(r[f"{b}_{key}"]) - int(r[f"{a}_{key}"]))
    n = len(rs)
    lo, hi = S.tango_interval(len(g), len(l), n) if n else (0, 0)
    return {"n": n, "A": sum(1 for r in rs if r[f"{a}_{key}"]), "B": sum(1 for r in rs if r[f"{b}_{key}"]), "gained": len(g), "lost": len(l),
            "net": len(g) - len(l), "p_exact": S.exact_mcnemar(len(g), len(l)), "p_clustered": S.clustered_signflip_p(list(nets.values())),
            "tango": (lo, hi), "cboot": S.cluster_bootstrap(cl, 4000) if n else (0, 0), "gain_ids": [r["id"] for r in g], "loss_ids": [r["id"] for r in l]}


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else 0.0


def fmt_p(d):
    return f"{d['A']}->{d['B']} (+{d['gained']}/-{d['lost']}, net {d['net']:+d}) p={d['p_exact']:.4f}, clustered p={d['p_clustered']:.4f}, Tango [{d['tango'][0]:+.3f},{d['tango'][1]:+.3f}], cluster-boot [{d['cboot'][0]:+.3f},{d['cboot'][1]:+.3f}]"


def write(data: dict, rows: list[dict], md: Path, csvp: Path, label: str) -> dict:
    keys = list(rows[0].keys())
    with open(csvp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    N = len(rows)
    L = [f"# E-B2 results: {label}\n"]
    L.append(f"Questions {N}, contracts {len({r['contract'] for r in rows})}, documents indexed (router, authorized+current) {data.get('n_docs')}.\n")
    L.append("## Arm metrics (document-aware, all means over questions)\n")
    L.append("| arm | all@12 | recall@5 | MRR | pool(30) all-spans | top-1 gold doc | gold doc in final 12 | source precision@12 |\n|---|---|---|---|---|---|---|---|")
    for a in ARMS:
        m = lambda k: statistics.mean(float(r[f"{a}_{k}"]) for r in rows)  # noqa: E731
        L.append(f"| {a} | {sum(1 for r in rows if r[f'{a}_all12'])}/{N} ({m('all12'):.3f}) | {m('recall5'):.3f} | {m('mrr'):.3f} | {m('pool_all'):.3f} | {m('top1_doc'):.3f} | {m('gold_doc_in12'):.3f} | {m('src_prec12'):.3f} |")
    res = {"N": N}
    L.append("\n## Paired comparisons, all-required-evidence Recall@12\n")
    for a, b in (("A", "B"), ("A", "C"), ("B", "C")):
        d = paired(rows, a, b)
        res[f"{a}{b}"] = d
        L.append(f"- **{b} vs {a}**: {fmt_p(d)}")
    for key, nm in (("pool_all", "candidate-pool all-spans (30)"), ("top1_doc", "top-1 gold document"), ("gold_doc_in12", "gold document in final 12")):
        for a, b in (("A", "B"), ("A", "C")):
            d = paired(rows, a, b, key)
            res[f"{a}{b}_{key}"] = d
            L.append(f"- {nm}, {b} vs {a}: {d['A']}->{d['B']} (+{d['gained']}/-{d['lost']}), p={d['p_exact']:.4f}")
    L.append("\n## Subgroups (all@12, gained/lost versus A)\n")
    L.append("| group | n | A | B (g/l) | C (g/l) | route active | route correct | route wrong |\n|---|---|---|---|---|---|---|---|")
    groups = [("style=" + s, (lambda s: lambda r: r["style"] == s)(s)) for s in sorted({r["style"] for r in rows})]
    groups += [("phrasing=" + p, (lambda p: lambda r: r["phrasing"] == p)(p)) for p in ("formal", "colloquial")]
    groups += [("entity-free styles", lambda r: r["style"] in ENTITY_FREE), ("duplicate-content controls", lambda r: r["dup"]), ("route inactive", lambda r: not r["route_active"]),
               ("route active", lambda r: r["route_active"])]
    groups += [("format=" + f, (lambda f: lambda r: r["format"] == f)(f)) for f in sorted({r["format"] for r in rows if r["format"]})]
    groups += [("category=" + c, (lambda c: lambda r: r["category"] == c)(c)) for c in sorted({r["category"] for r in rows})]
    res["groups"] = {}
    for nm, fn in groups:
        s = [r for r in rows if fn(r)]
        if not s:
            continue
        b, c = paired(rows, "A", "B", sub=fn), paired(rows, "A", "C", sub=fn)
        res["groups"][nm] = {"n": len(s), "B": (b["gained"], b["lost"]), "C": (c["gained"], c["lost"])}
        L.append(f"| {nm} | {len(s)} | {b['A']} | {b['B']} (+{b['gained']}/-{b['lost']}) | {c['B']} (+{c['gained']}/-{c['lost']}) | {sum(1 for r in s if r['route_active'])} | {sum(1 for r in s if r['route_outcome'].startswith('correct'))} | {sum(1 for r in s if r['route_outcome']=='wrong')} |")
    L.append("\n## Document identity (separate from chunk recall)\n")
    oc = Counter(r["route_outcome"] for r in rows)
    act = oc["correct"] + oc["wrong"] + oc["correct-other-copy"]
    res["identity"] = {"active": act, "wrong": oc["wrong"], "correct": oc["correct"] + oc["correct-other-copy"], "inactive": oc["inactive"]}
    L.append(f"Routed (active) {act}/{N}; correct {oc['correct'] + oc['correct-other-copy']}; **wrong {oc['wrong']}**; inactive {oc['inactive']}. Precision when active: "
             f"{(oc['correct'] + oc['correct-other-copy']) / act if act else float('nan'):.3f}; coverage of questions: {act / N:.3f}.")
    L.append("\n| style | n | active | correct | wrong | inactive |\n|---|---|---|---|---|---|")
    for s in sorted({r["style"] for r in rows}):
        ss = [r for r in rows if r["style"] == s]
        c = Counter(r["route_outcome"] for r in ss)
        L.append(f"| {s} | {len(ss)} | {len(ss) - c['inactive']} | {c['correct'] + c['correct-other-copy']} | {c['wrong']} | {c['inactive']} |")
    L.append("\nSignal accuracy (routed documents carrying the signal that are gold documents):\n")
    sig = defaultdict(lambda: [0, 0])
    for r in rows:
        if r["route_active"] and r["route_signals"]:
            for sname in r["route_signals"].split("+"):
                sig[sname][0] += 1
                sig[sname][1] += r["route_outcome"].startswith("correct")
    for k, (n, c) in sorted(sig.items()):
        L.append(f"- {k}: routed questions {n}, correct {c} ({c / n:.2f})")
    L.append("\n## Wrong-document promotion\n")
    for a in ("B", "C"):
        ev = [r for r in rows if r[f"{a}_wdp_event"]]
        pw = sum(r[f"{a}_promoted_wrong_doc"] for r in rows)
        pr = sum(r[f"{a}_promoted"] for r in rows)
        res[f"wdp_{a}"] = len(ev)
        L.append(f"- Arm {a}: wrong-document-promotion events (route active, no routed document is a gold document, >= 1 non-gold chunk newly in the final 12) **{len(ev)}** "
                 f"({len(ev) / N:.3%} of questions); non-gold chunks newly promoted into final 12: {pw} of {pr} promoted chunks overall. "
                 f"Questions where a gold-document chunk was displaced from the final 12: {sum(1 for r in rows if r[f'{a}_gold_doc_chunks_displaced'])}.")
    L.append("\n## Activation, clause coverage, latency\n")
    L.append("| style | n | route active | clause detected (extended lexicon) | arm C used scoped tags |\n|---|---|---|---|---|")
    for s in sorted({r["style"] for r in rows}):
        ss = [r for r in rows if r["style"] == s]
        L.append(f"| {s} | {len(ss)} | {sum(1 for r in ss if r['route_active'])} | {sum(1 for r in ss if r['clause'])} | {sum(1 for r in ss if r['route_active'] and r['clause'])} |")
    for a in ("B", "C"):
        ex = [r[f"{a}_extra_s"] for r in rows]
        L.append(f"\n- Arm {a} extra latency (routing + scoped retrieval + fusion): p50 {pct(ex, .5):.3f}s, p95 {pct(ex, .95):.3f}s; route-only p50 {pct([r['route_time_s'] for r in rows], .5) * 1000:.1f} ms, p95 {pct([r['route_time_s'] for r in rows], .95) * 1000:.1f} ms. Baseline A p50 {pct([r['A_time_s'] for r in rows], .5):.3f}s.")
        res[f"lat_{a}"] = (pct(ex, .5), pct(ex, .95))
    L.append(f"- Resources: {json.dumps(data.get('resources', {}))}")
    if "scope_test" in data:
        L.append(f"- Explicit-scope / authorization test: {json.dumps(data['scope_test'])}")
        res["scope_test"] = data["scope_test"]
    L.append("\n## Gains and regressions (ids)\n")
    for a, b in (("A", "B"), ("A", "C")):
        d = res[f"{a}{b}"]
        L.append(f"- {b} vs {a} gains: {', '.join(i[:48] for i in d['gain_ids']) or 'none'}")
        L.append(f"- {b} vs {a} losses: {', '.join(i[:48] for i in d['loss_ids']) or 'none'}")
    L.append("\n## Wrong-route cases (every one)\n")
    for r in rows:
        if r["route_outcome"] == "wrong":
            L.append(f"- `{r['id']}` style={r['style']} phrasing={r['phrasing']} score={r['route_score']} signals={r['route_signals']} A/B/C all12={int(r['A_all12'])}/{int(r['B_all12'])}/{int(r['C_all12'])} promoted_wrong B/C={r['B_promoted_wrong_doc']}/{r['C_promoted_wrong_doc']}")
    md.write_text("\n".join(L) + "\n")
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--collect", required=True)
    ap.add_argument("--out-md", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    data = json.load(open(a.collect))
    rows = build_rows(data)
    res = write(data, rows, Path(a.out_md), Path(a.out_csv), a.label or a.set)
    json.dump({k: v for k, v in res.items() if k != "groups"}, open(Path(a.out_md).with_suffix(".json"), "w"), default=str, indent=1)
    print(Path(a.out_md).read_text()[:3000])


if __name__ == "__main__":
    main()
