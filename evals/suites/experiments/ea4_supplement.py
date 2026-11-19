"""E-A4 supplementary tables requested at execution authorization (Tier 1 / Tier 2 / combined; per handle style; same-company
siblings; repeat-ingest consistency). Descriptive: they add exact tests and intervals to groups the frozen report lists, and decide nothing.

  python ea4_supplement.py --collect collect.json --md ea4_supplement.md        (backend venv python, PYTHONPATH=<repo>/backend/src)
"""
import argparse, json, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea4_common as C, ea4_stats as S  # noqa: E401,E402

ap = argparse.ArgumentParser(); ap.add_argument("--collect", required=True); ap.add_argument("--md", required=True)
a = ap.parse_args()
Q = json.load(open(a.collect))["questions"]
for q in Q:
    q.setdefault("contract", Path(q["gold_docs"][0]).stem)
P = {k: {q["id"]: bool(C.metrics([tuple(g) for g in q["gold"]], q["arms"][arm]["cands"][:12])["all@12"]) for q in Q}
     for k, arm in (("A", "base:A30"), ("K", "kag:K30"), ("A2", "base2:A30"), ("K2", "kag2:K30"))}
act = {q["id"]: q["arms"]["kag:K30"]["plan_active"] for q in Q}
by = {q["id"]: q for q in Q}


def row(name, ids, x="A", y="K"):
    g = [i for i in ids if P[y][i] and not P[x][i]]
    l = [i for i in ids if P[x][i] and not P[y][i]]
    n = len(ids)
    if n == 0:
        return f"| {name} | 0 | - | - | - | - | - | - | - | - | - | - |"
    d = defaultdict(int)
    for i in ids: d[by[i]["contract"]] += 0
    for i in g: d[by[i]["contract"]] += 1
    for i in l: d[by[i]["contract"]] -= 1
    cp = S.clopper_pearson(len(g), len(g) + len(l)) if g or l else None
    tg = S.tango_interval(len(g), len(l), n) if n else (0, 0)
    return (f"| {name} | {n} | {sum(P[x][i] for i in ids)} | {sum(P[y][i] for i in ids)} | {len(g)} | {len(l)} | {len(g)-len(l):+d} ({(len(g)-len(l))/n:+.1%}) | "
            f"{S.exact_mcnemar(len(g), len(l)):.4f} | {S.clustered_signflip_p(list(d.values())):.4f} | "
            + (f"[{cp[0]:.2f}, {cp[1]:.2f}]" if cp else "n/a") + f" | [{tg[0]:+.3f}, {tg[1]:+.3f}] | {sum(act[i] for i in ids)}/{n} |")


H = ("| group | n | A30 pass | K30 pass | gained | lost | net | exact p | contract-clustered p | CI gain share (exact) | Tango CI of difference | plan active |\n"
     "|---|---|---|---|---|---|---|---|---|---|---|---|")
ids = [q["id"] for q in Q]
L = ["# E-A4 supplementary tables (descriptive; the frozen report decides the verdict)\n",
     "## Tier 1 (fresh files and companies), Tier 2 (previous distractor-only), combined, primary ingest pair\n", H,
     row("Tier 1 only", [i for i in ids if by[i]["tier"] == 1]), row("Tier 2 only", [i for i in ids if by[i]["tier"] == 2]), row("Combined", ids), ""]
L += ["## Same, replicate ingest pair (K30 ingest 2 vs A30 ingest 2)\n", H,
      row("Tier 1 only", [i for i in ids if by[i]["tier"] == 1], "A2", "K2"), row("Tier 2 only", [i for i in ids if by[i]["tier"] == 2], "A2", "K2"), row("Combined", ids, "A2", "K2"), ""]
names = {"named_plain": "company-named (no same-company sibling)", "named_family": "company-named, same-company sibling(s) present",
         "company_unnamed_dated": "company-unnamed, date-identified", "title_only": "title-only", "exact_filename": "exact filename"}
L += ["## By handle style (primary pair)\n", H] + [row(f"{names[s]}", [i for i in ids if by[i]["style"] == s]) for s in names]
L += [row("same-company sibling in library (any style)", [i for i in ids if by[i]["same_company_docs"]]),
      row("PDF-format gold documents", [i for i in ids if by[i]["format"] == "pdf"]), row("text-format gold documents", [i for i in ids if by[i]["format"] == "txt"]),
      row("KAG plan active", [i for i in ids if act[i]]), row("KAG plan inactive", [i for i in ids if not act[i]]), ""]
L += ["## Tier by style (primary pair)\n", H] + [row(f"Tier {t}: {names[s]}", [i for i in ids if by[i]["style"] == s and by[i]["tier"] == t]) for t in (1, 2) for s in names]
dif = lambda x, y: sorted(i for i in ids if P[x][i] != P[y][i])
L += ["", "## Repeat-ingest consistency\n",
      f"- Baseline ingest 1 vs 2: pass/fail differs on {len(dif('A','A2'))} of {len(ids)} questions. KAG ingest 1 vs 2: differs on {len(dif('K','K2'))}: {', '.join(dif('K','K2')) or 'none'}.",
      f"- Gains/losses ingest 1: {sum(P['K'][i] and not P['A'][i] for i in ids)}/{sum(P['A'][i] and not P['K'][i] for i in ids)}; ingest 2: {sum(P['K2'][i] and not P['A2'][i] for i in ids)}/{sum(P['A2'][i] and not P['K2'][i] for i in ids)}.",
      f"- Questions that are gains in both ingests: {sum(1 for i in ids if P['K'][i] and not P['A'][i] and P['K2'][i] and not P['A2'][i])}; losses in both: {sum(1 for i in ids if P['A'][i] and not P['K'][i] and P['A2'][i] and not P['K2'][i])}."]
for i in dif("K", "K2"):
    L.append(f"  - `{i}`: K30 ingest 1 {'pass' if P['K'][i] else 'fail'}, ingest 2 {'pass' if P['K2'][i] else 'fail'} (baseline {'pass' if P['A'][i] else 'fail'}/{'pass' if P['A2'][i] else 'fail'}).")
Path(a.md).write_text("\n".join(L)); print("\n".join(L))
