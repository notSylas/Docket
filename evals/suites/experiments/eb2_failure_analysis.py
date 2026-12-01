"""E-B2 failure analysis: wrong routes, losses, duplicate controls, residual failures of arm C, tag coverage, run-to-run noise, router resources.

  python eb2_failure_analysis.py --set conf|dev --collect <json> [--repeat <json>] --out eb2_failure_analysis_<set>.md
Read-only on the scratch indexes (mode=ro&immutable=1); CPU only."""
from __future__ import annotations

import argparse
import json
import resource
import sqlite3
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eb2_common as C  # noqa: E402
import eb2_report as R  # noqa: E402

CATMAP = {"Anti-Assignment": "anti_assignment", "Audit Rights": "audit_rights", "Exclusivity": "exclusivity", "Governing Law": "governing_law",
          "Insurance": "insurance", "Non-Compete": "non_compete", "Renewal Term": "renewal", "Termination For Convenience": "termination_for_convenience",
          "Expiration Date": "expiration"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--collect", required=True)
    ap.add_argument("--repeat")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from docket.eval.scoring import normalize_text

    data = json.load(open(a.collect))
    rows = R.build_rows(data)
    byid = {q["id"]: q for q in data["questions"]}
    db = C.WORK / ("conf-data" if a.set == "conf" else "dev-data") / "docket.sqlite3"
    con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    docs = {Path(fp).name.lower(): ev for ev, fp in con.execute("select id, file_path from evidence_versions")}
    chunks: dict[str, list] = {}
    for cid, ev, t in con.execute("select id, evidence_version_id, text from chunks"):
        chunks.setdefault(ev, []).append((cid, normalize_text(t)))
    tags: dict[str, set] = {}
    for ct, cid in con.execute("select clause_type, chunk_id from kag_document_clauses"):
        tags.setdefault(cid, set()).add(ct)
    L = [f"# E-B2 failure analysis ({a.set})\n"]
    # 1. wrong routes
    L.append("## Wrong routes (every case)\n")
    wr = [r for r in rows if r["route_outcome"] == "wrong"]
    if not wr:
        L.append("None.\n")
    for r in wr:
        q = byid[r["id"]]
        L.append(f"- `{r['id']}` ({r['style']}, {r['phrasing']}): question: *{q['question']}*; gold: {q['gold_docs']}; routed: {q['res']['route']['names']}; "
                 f"signals {q['res']['route']['signals']}; candidate scores {q['res']['route']['candidates']}; A/B/C all@12 = {int(r['A_all12'])}/{int(r['B_all12'])}/{int(r['C_all12'])}; "
                 f"non-gold chunks newly promoted B/C = {r['B_promoted_wrong_doc']}/{r['C_promoted_wrong_doc']}.")
    # 2. losses
    L.append("\n## Regressions versus A (every case)\n")
    for arm in ("B", "C"):
        for r in rows:
            if r["A_all12"] and not r[f"{arm}_all12"]:
                q = byid[r["id"]]
                gd = {R.base(d) for d in q["gold_docs"]}
                srcA = [R.base(c["src"]) for c in q["res"]["A"]["pool"][:12]]
                srcX = [R.base(c["src"]) for c in q["res"][arm]["pool"][:12]]
                L.append(f"- {arm} loses `{r['id']}` ({r['style']}, {r['phrasing']}, dup={r['dup']}): route {r['route_outcome']} {q['res']['route']['names'][:2]}; scoped chunks {r[f'{arm}_scoped_n']}; "
                         f"gold-doc chunks in final 12: A {sum(1 for s in srcA if s in gd)} -> {arm} {sum(1 for s in srcX if s in gd)}; non-gold promoted {r[f'{arm}_promoted_wrong_doc']}; clause {r['clause'] or 'none'}.")
    # 3. duplicate controls
    L.append("\n## Duplicate-content controls\n")
    dups = [r for r in rows if r["dup"]]
    c = Counter(r["route_outcome"] for r in dups)
    L.append(f"{len(dups)} questions on contracts that have a byte-identical copy; routes: {dict(c)}. A/B/C all@12: "
             f"{sum(1 for r in dups if r['A_all12'])}/{sum(1 for r in dups if r['B_all12'])}/{sum(1 for r in dups if r['C_all12'])}.")
    for r in dups:
        if r["style"] == "filename":
            q = byid[r["id"]]
            named = R.base(q["named_file"])
            got = {a_: any(R.base(x["src"]) == named for x in q["res"][a_]["pool"][:12]) for a_ in ("A", "B", "C")}
            L.append(f"- filename-on-duplicate `{r['id']}` named copy `{named[-22:]}`: named copy present in final 12 A/B/C = {got['A']}/{got['B']}/{got['C']}; route {r['route_outcome']}.")
    # 4. residual failures of C
    L.append("\n## Residual failures of arm C (all@12 = false)\n")
    fails = [r for r in rows if not r["C_all12"]]
    cls = Counter()
    for r in fails:
        q = byid[r["id"]]
        if not r["route_active"]:
            k = "route inactive"
        elif r["route_outcome"] == "wrong":
            k = "route wrong"
        elif not r["clause"]:
            k = "route ok, clause not detected"
        else:
            gd = [R.base(d) for d in q["gold_docs"]]
            gn = normalize_text(q["gold"][0][0])
            gids = [cid for d in gd if d in docs for cid, t in chunks[docs[d]] if gn in t]
            oc = r["clause"]
            if not any(oc in tags.get(g, ()) for g in gids):
                k = "route ok, clause detected, gold chunk untagged (clause type may differ from category)"
            else:
                k = "route ok, clause detected, gold chunk tagged, still outside final 12"
        cls[k] += 1
    for k, v in cls.most_common():
        L.append(f"- {k}: {v}")
    L.append(f"\nTotal residual failures of C: {len(fails)} of {len(rows)}. Inactive routes by style: {dict(Counter(r['style'] for r in rows if not r['route_active']))}; "
             f"reasons: {dict(Counter(r['route_reason'].split(' (')[0] for r in rows if not r['route_active']))}.")
    # 5. tag coverage of gold chunks
    L.append("\n## Clause-tag coverage of gold chunks (this set)\n")
    cov = Counter()
    for r in rows:
        oc = CATMAP.get(r["category"])
        if not oc:
            continue
        q = byid[r["id"]]
        gn = normalize_text(q["gold"][0][0])
        gids = [cid for d in {R.base(x) for x in q["gold_docs"]} if d in docs for cid, t in chunks[docs[d]] if gn in t]
        cov[(r["category"], any(oc in tags.get(g, ()) for g in gids))] += 1
    cats = sorted({k[0] for k in cov})
    tot_t = sum(v for k, v in cov.items() if k[1])
    tot = sum(cov.values())
    L.append(f"Gold chunk carries its own category's tag for {tot_t}/{tot} questions ({tot_t / tot:.0%}). By category: " +
             "; ".join(f"{c} {cov[(c, True)]}/{cov[(c, True)] + cov[(c, False)]}" for c in cats))
    det = sum(1 for r in rows if r["clause"])
    L.append(f"\nExtended-lexicon clause detection on this set: {det}/{len(rows)} questions; by phrasing: " +
             ", ".join(f"{p} {sum(1 for r in rows if r['phrasing'] == p and r['clause'])}/{sum(1 for r in rows if r['phrasing'] == p)}" for p in ("formal", "colloquial")) +
             " (date questions carry no clause by design).")
    # 6. repeat noise
    if a.repeat:
        d2 = json.load(open(a.repeat))
        r2 = R.build_rows(d2)
        m1 = {r["id"]: r for r in rows}
        diff = {arm: sum(1 for r in r2 if r[f"{arm}_all12"] != m1[r["id"]][f"{arm}_all12"]) for arm in ("A", "B", "C")}
        same_final = sum(1 for q1, q2 in zip(data["questions"], d2["questions"]) if [c["id"] for c in q1["res"]["A"]["pool"][:12]] == [c["id"] for c in q2["res"]["A"]["pool"][:12]])
        L.append(f"\n## Run-to-run noise (repeat query pass on the same index)\n\nall@12 outcome differs between passes: A {diff['A']}, B {diff['B']}, C {diff['C']} of {len(rows)}; arm A final-12 identical for {same_final}/{len(rows)}.")
    # 7. router resources (index build memory/time, per-route time)
    from sqlalchemy import create_engine, text

    import eb2_router as RT
    eng = create_engine(f"sqlite:///file:{db}?mode=ro&immutable=1&uri=true")
    with eng.connect() as cn:
        elig = {x[0] for x in cn.execute(text("select ev.id from evidence_versions ev join sources s on s.id=ev.source_id where s.status='ACTIVE' and ev.status='READY'"))}
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    tracemalloc.start()
    t = time.perf_counter()
    ix = RT.RouterIndex(eng, elig)
    build = time.perf_counter() - t
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    L.append(f"\n## Router resources ({ix.n_docs} documents)\n\nIndex build (one-off per process, reads documents/doc_text/tags): {build:.2f} s, Python heap retained {cur / 2**20:.1f} MB (peak during build {peak / 2**20:.1f} MB); "
             f"per-query route time p50 {R.pct([r['route_time_s'] for r in rows], .5) * 1000:.1f} ms, p95 {R.pct([r['route_time_s'] for r in rows], .95) * 1000:.1f} ms. "
             f"Process peak RSS before build {rss0:.0f} MB.")
    Path(a.out).write_text("\n".join(L) + "\n")
    print("\n".join(L)[:6000])


if __name__ == "__main__":
    main()
