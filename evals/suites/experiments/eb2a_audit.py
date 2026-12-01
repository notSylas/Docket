"""E-B2 independent audit (read-only, CPU only, no retrieval, no model).

Recomputes every headline number of eb2_results.md from the RAW collect outputs with its own implementation of the scorer and the statistics
(it does not import eb2_report/ea4_stats), checks the freeze manifest, dataset validity and independence, and evaluates the ten pre-registered
criteria. Usage:  python eb2a_audit.py [--out eb2a_audit_numbers.json]
Environment overrides: EB2_WORK (default ~/docket-eb2), EB2_EA4, EB2_EA3, EB2_REPO (repo root, default: two levels above this file)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sqlite3
import statistics
import sys
import time
import tracemalloc
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("EB2_REPO", HERE.parents[2]))
HOME = Path.home()
WORK = Path(os.environ.get("EB2_WORK", HOME / "docket-eb2"))
EA4 = Path(os.environ.get("EB2_EA4", HOME / "docket-ea4"))
EA3 = Path(os.environ.get("EB2_EA3", HOME / "docket-ea3"))
sys.path.insert(0, str(REPO / "backend" / "src"))
sys.path.insert(0, str(HERE))
from docket.eval.scoring import normalize_text  # noqa: E402  (shared normaliser only)

ARMS = ("A", "B", "C")


# ------------------------------------------------------------------ own statistics
def exact_mcnemar(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def signflip_p(nets: list[int]) -> float:
    w = [abs(x) for x in nets if x]
    if not w:
        return 1.0
    obs = abs(sum(nets))
    dist = {0: 1}
    for x in w:
        nd: dict[int, int] = defaultdict(int)
        for s, c in dist.items():
            nd[s + x] += c
            nd[s - x] += c
        dist = nd
    return min(1.0, sum(c for s, c in dist.items() if abs(s) >= obs) / 2 ** len(w))


def cluster_boot(by_cluster: dict, n_boot=5000, seed=11) -> tuple[float, float]:
    rng = random.Random(seed)
    cl = list(by_cluster.values())
    out = []
    for _ in range(n_boot):
        s = [cl[rng.randrange(len(cl))] for _ in cl]
        cnt = sum(len(c) for c in s)
        out.append(sum(sum(c) for c in s) / cnt if cnt else 0.0)
    out.sort()
    return out[int(0.025 * n_boot)], out[int(0.975 * n_boot) - 1]


def wilson_diff_ci(b: int, c: int, n: int):
    """Paired difference CI by the Newcombe-Wilson hybrid for matched pairs is overkill; report a simple Wald/Agresti interval as a sanity check."""
    d = (b - c) / n
    se = math.sqrt(max(b + c - (b - c) ** 2 / n, 0)) / n
    return d - 1.96 * se, d + 1.96 * se


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, math.ceil(q * len(xs)) - 1)] if xs else float("nan")


# ------------------------------------------------------------------ own scorer
def base(n: str) -> str:
    return Path(n).name.lower()


def score(q: dict, cands: list[dict]) -> dict:
    gd = {base(d) for d in q["gold_docs"]}
    spans = [normalize_text(s) for s, _ in q["gold"]]
    txt = [normalize_text(c["text"]) for c in cands]
    src = [base(c["src"]) for c in cands]

    def covered(k):
        return all(any(src[i] in gd and s in txt[i] for i in range(min(k, len(cands)))) for s in spans)

    top = src[:12]
    return {"all12": covered(12), "pool": covered(len(cands)), "top1": bool(src) and src[0] in gd, "gd12": any(s in gd for s in top)}


def route_class(q: dict, route: dict) -> str:
    if not route["active"]:
        return "inactive"
    gd = {base(d) for d in q["gold_docs"]}
    names = {base(n) for n in route["names"]}
    if q.get("duplicate_control") and q.get("style") == "filename" and q.get("named_file"):
        return "correct" if base(q["named_file"]) in names else "wrong"
    return "correct" if names & gd else "wrong"


def load(name: str) -> dict:
    return json.load(open(WORK / "out" / f"{name}.json"))


def rows_for(data: dict) -> list[dict]:
    rows = []
    for q in data["questions"]:
        r = q["res"]
        row = {"id": q["id"], "contract": q.get("contract") or base(q["gold_docs"][0]), "style": q["style"], "phrasing": q["phrasing"],
               "category": q["category"], "dup": bool(q.get("duplicate_control")), "rc": route_class(q, r["route"]), "active": r["route"]["active"],
               "clause": r["clause"] or "", "q": q, "r": r}
        fin = {}
        for a in ARMS:
            s = score(q, r[a]["pool"])
            for k, v in s.items():
                row[f"{a}_{k}"] = v
            fin[a] = [c["id"] for c in r[a]["pool"][:12]]
        gd = {base(d) for d in q["gold_docs"]}
        for a in ("B", "C"):
            srcs = {c["id"]: base(c["src"]) for c in r[a]["pool"][:12]}
            promoted = [i for i in fin[a] if i not in set(fin["A"])]
            row[f"{a}_wdp"] = row["rc"] == "wrong" and any(srcs[i] not in gd for i in promoted)
        rows.append(row)
    return rows


def paired(rows, a, b, key="all12", sub=None):
    rs = [r for r in rows if sub is None or sub(r)]
    g = [r for r in rs if not r[f"{a}_{key}"] and r[f"{b}_{key}"]]
    l = [r for r in rs if r[f"{a}_{key}"] and not r[f"{b}_{key}"]]
    nets: dict = defaultdict(int)
    for r in g:
        nets[r["contract"]] += 1
    for r in l:
        nets[r["contract"]] -= 1
    cl: dict = defaultdict(list)
    for r in rs:
        cl[r["contract"]].append(int(r[f"{b}_{key}"]) - int(r[f"{a}_{key}"]))
    return {"n": len(rs), "base": sum(r[f"{a}_{key}"] for r in rs), "arm": sum(r[f"{b}_{key}"] for r in rs), "gained": len(g), "lost": len(l),
            "net": len(g) - len(l), "p": exact_mcnemar(len(g), len(l)), "p_cl": signflip_p(list(nets.values())),
            "wald": wilson_diff_ci(len(g), len(l), max(1, len(rs))), "boot": cluster_boot(cl) if rs else (0, 0),
            "gain_ids": [r["id"] for r in g], "loss_ids": [r["id"] for r in l]}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "eb2a_audit_numbers.json"))
    a = ap.parse_args()
    N: dict = {}
    # ---------------- 1. freeze manifest
    man = json.load(open(HERE / "eb2_manifest.json"))
    bad, ok = [], 0
    for f, h in man["code_sha256"].items():
        if not (HERE / f).exists():
            bad.append((f, "missing"))
        elif sha(HERE / f) != h:
            bad.append((f, "changed"))
        else:
            ok += 1
    N["freeze"] = {"files_ok": ok, "mismatch": bad}
    N["freeze"]["timeline"] = {k: time.strftime("%F %T", time.localtime(p.stat().st_mtime)) for k, p in
                               {"router": HERE / "eb2_router.py", "lexicon": HERE / "eb2_lexicon.py", "arms": HERE / "eb2_arms.py", "questions": HERE / "eb2_questions.json",
                                "prereg": HERE / "eb2_preregistration.md", "manifest": HERE / "eb2_manifest.json", "conf_run": WORK / "out" / "conf.json",
                                "dev_run": WORK / "out" / "dev.json", "repeat_run": WORK / "out" / "conf_repeat.json"}.items()}
    # ---------------- 2. data + metrics
    conf, dev, rep = load("conf"), load("dev"), load("conf_repeat")
    out_sets = {}
    for nm, d in (("conf", conf), ("dev", dev)):
        rows = rows_for(d)
        out_sets[nm] = rows
    N["metrics"] = {}
    for nm, rows in out_sets.items():
        n = len(rows)
        m = {"n": n, "contracts": len({r["contract"] for r in rows})}
        for arm in ARMS:
            for k in ("all12", "pool", "top1", "gd12"):
                m[f"{arm}_{k}"] = sum(r[f"{arm}_{k}"] for r in rows)
        for pair in (("A", "B"), ("A", "C"), ("B", "C")):
            p = paired(out_sets[nm], *pair)
            m["".join(pair)] = {k: v for k, v in p.items() if k not in ("gain_ids", "loss_ids")}
            m["".join(pair)]["gain_ids"], m["".join(pair)]["loss_ids"] = p["gain_ids"], p["loss_ids"]
        N["metrics"][nm] = m
    rows = out_sets["conf"]
    # cross-check against the frozen per-question CSV
    import csv
    csvrows = {r["id"]: r for r in csv.DictReader(open(HERE / "eb2_per_question_confirmation.csv"))}
    mism = Counter()
    for r in rows:
        c = csvrows[r["id"]]
        for arm in ARMS:
            if str(r[f"{arm}_all12"]) != c[f"{arm}_all12"]:
                mism[f"{arm}_all12"] += 1
            if str(r[f"{arm}_top1_doc" if False else f"{arm}_top1"]) != c[f"{arm}_top1_doc"]:
                mism[f"{arm}_top1"] += 1
    N["csv_crosscheck_mismatches"] = dict(mism)
    # repeat pass
    rrows = rows_for(rep)
    N["repeat_pass"] = {arm: sum(1 for x, y in zip(rows, rrows) if x[f"{arm}_all12"] != y[f"{arm}_all12"]) for arm in ARMS}
    N["repeat_pass"]["A_final12_identical"] = sum(1 for x, y in zip(conf["questions"], rep["questions"])
                                                  if [c["id"] for c in x["res"]["A"]["pool"][:12]] == [c["id"] for c in y["res"]["A"]["pool"][:12]])
    # ---------------- 3. subgroups
    ent_free = {"para_title", "partial_title", "title_year", "date_only", "counterparty"}
    groups = {}
    for s in sorted({r["style"] for r in rows}):
        groups[f"style={s}"] = (lambda s: lambda r: r["style"] == s)(s)
    for p_ in ("formal", "colloquial"):
        groups[f"phrasing={p_}"] = (lambda p_: lambda r: r["phrasing"] == p_)(p_)
    groups["entity-free styles"] = lambda r: r["style"] in ent_free
    groups["duplicate controls"] = lambda r: r["dup"]
    groups["route inactive"] = lambda r: not r["active"]
    groups["excl date_only"] = lambda r: r["style"] != "date_only"
    groups["excl dup controls"] = lambda r: not r["dup"]
    groups["excl date_only+dup"] = lambda r: r["style"] != "date_only" and not r["dup"]
    groups["entity-free excl date_only"] = lambda r: r["style"] in ent_free - {"date_only"}
    ef_report = {"para_title", "partial_title", "title_year", "date_only"}                       # eb2_report.ENTITY_FREE restricted to confirmation styles
    groups["entity-free (eb2_report definition, no counterparty)"] = lambda r: r["style"] in ef_report
    groups["entity-free (eb2_report definition) excl date_only"] = lambda r: r["style"] in ef_report - {"date_only"}
    N["subgroups_conf"] = {}
    for k, fn in groups.items():
        sub = [r for r in rows if fn(r)]
        N["subgroups_conf"][k] = {"n": len(sub), "A": sum(r["A_all12"] for r in sub)}
        for arm in ("B", "C"):
            p = paired(rows, "A", arm, sub=fn)
            N["subgroups_conf"][k][arm] = {"arm": p["arm"], "g": p["gained"], "l": p["lost"], "p": p["p"], "p_cl": p["p_cl"]}
    # leave-one-style-out sensitivity
    N["leave_one_style_out"] = {}
    for s in sorted({r["style"] for r in rows}):
        fn = (lambda s: lambda r: r["style"] != s)(s)
        N["leave_one_style_out"][s] = {arm: (lambda p: (p["gained"], p["lost"], round(p["p"], 5), round(p["p_cl"], 5)))(paired(rows, "A", arm, sub=fn)) for arm in ("B", "C")}
    # ---------------- 4. document identity
    idc = Counter(r["rc"] for r in rows)
    N["identity_conf"] = dict(idc)
    N["identity_dev"] = dict(Counter(r["rc"] for r in out_sets["dev"]))
    N["identity_by_style_conf"] = {s: dict(Counter(r["rc"] for r in rows if r["style"] == s)) for s in sorted({r["style"] for r in rows})}
    N["wdp"] = {arm: sum(r[f"{arm}_wdp"] for r in rows) for arm in ("B", "C")}
    # duplicate attribution
    dup = [r for r in rows if r["dup"]]
    da = {"n": len(dup), "route_class": dict(Counter(r["rc"] for r in dup))}
    da["A_B_C_pass"] = [sum(r[f"{a_}_all12"] for r in dup) for a_ in ARMS]
    nf = [r for r in rows if r["dup"] and r["style"] == "filename"]
    da["filename_on_dup"] = []
    for r in nf:
        route = r["r"]["route"]
        q = r["q"]
        da["filename_on_dup"].append({"id": r["id"], "named_file": q["named_file"], "route_names": route["names"], "named_files_flagged": route["named_files"],
                                      "A": r["A_all12"], "B": r["B_all12"], "C": r["C_all12"]})
    N["duplicates"] = da
    # ---------------- 5. latency / memory from recorded data
    N["latency"] = {}
    for nm, d in (("conf", conf), ("dev", dev)):
        qs = d["questions"]
        N["latency"][nm] = {a_: {"p50": pct([q["res"][a_]["extra_s"] for q in qs], .5), "p95": pct([q["res"][a_]["extra_s"] for q in qs], .95)} for a_ in ("B", "C")}
        N["latency"][nm]["route_ms"] = {"p50": 1000 * pct([q["res"]["route"]["time_s"] for q in qs], .5), "p95": 1000 * pct([q["res"]["route"]["time_s"] for q in qs], .95)}
        N["latency"][nm]["A_p50"] = pct([q["res"]["A"]["time_s"] for q in qs], .5)
        N["latency"][nm]["resources"] = d["resources"]
    # ---------------- 6. criteria (confirmation), exactly as written in eb2_preregistration.md section 6
    crit = {}
    Ntot = len(rows)
    pB, pC = N["metrics"]["conf"]["AB"], N["metrics"]["conf"]["AC"]
    holm = lambda p1, p2: sorted([p1, p2])  # noqa: E731
    pvals = {"B": pB["p"], "C": pC["p"]}
    srt = sorted(pvals.items(), key=lambda kv: kv[1])
    holm_adj = {}
    mx = 0.0
    for i, (k, v) in enumerate(srt):
        mx = max(mx, min(1.0, v * (len(srt) - i)))
        holm_adj[k] = mx
    for arm, p in (("B", pB), ("C", pC)):
        c = {}
        c[1] = (p["p"] < .05 and holm_adj[arm] < .05 and p["gained"] > p["lost"], f"+{p['gained']}/-{p['lost']} p={p['p']:.2e} holm={holm_adj[arm]:.2e}")
        c[2] = (p["p_cl"] < .05, f"clustered p={p['p_cl']:.2e}")
        thr = max(6, math.ceil(0.03 * Ntot))
        c[3] = (p["net"] >= thr, f"net {p['net']} vs {thr}")
        c[4] = (p["lost"] <= 3 and p["lost"] <= p["gained"] / 3, f"lost {p['lost']} <= min(3,{p['gained'] / 3:.1f})")
        act = sum(1 for r in rows if r["active"])
        wrong = idc["wrong"]
        c[5] = (wrong <= .05 * act and N["wdp"][arm] <= .03 * Ntot, f"wrong {wrong}/{act}, wdp events {N['wdp'][arm]}")
        d1 = (N["metrics"]["conf"][f"{arm}_top1"] - N["metrics"]["conf"]["A_top1"]) / Ntot * 100
        d2 = (N["metrics"]["conf"][f"{arm}_gd12"] - N["metrics"]["conf"]["A_gd12"]) / Ntot * 100
        c[6] = (d1 >= -1 and d2 >= -1, f"top1 {d1:+.1f} pts, gd12 {d2:+.1f} pts")
        viol = []
        for k, v in N["subgroups_conf"].items():
            if (k.startswith("style=") or k.startswith("phrasing=") or k == "duplicate controls") and v["n"] >= 20:
                if v[arm]["l"] - v[arm]["g"] > 1:
                    viol.append(k)
        c[7] = (not viol, f"violations: {viol}")
        c[8] = (conf["scope_test"]["violations"] == 0 and all(r["r"][a_]["pool"] is not None for a_ in ARMS for r in rows[:1]), f"scope test {conf['scope_test']}")
        lat = N["latency"]["conf"][arm]
        grow = conf["resources"]["peak_rss_mb"] - conf["resources"]["rss_before_mb"]
        c[9] = (lat["p50"] <= .10 and lat["p95"] <= .25, f"p50 {lat['p50']:.3f}s p95 {lat['p95']:.3f}s; query-phase RSS growth (whole process incl. baseline) {grow:.0f} MB; router heap measured separately below")
        dp = paired(rows, "A", arm, sub=lambda r: r["dup"])
        wr = sum(1 for r in dup if r["rc"] == "wrong")
        c[10] = (dp["net"] >= 0 and wr == 0, f"dup net {dp['net']:+d} (+{dp['gained']}/-{dp['lost']}), wrong routes on dup {wr}")
        crit[arm] = c
    N["criteria"] = {arm: {str(k): [bool(v[0]), v[1]] for k, v in c.items()} for arm, c in crit.items()}
    # C vs B credit rule
    pBC = N["metrics"]["conf"]["BC"]
    N["c_beyond_b"] = {"net": pBC["net"], "ok": pBC["net"] >= 3}
    # ---------------- 7. dataset integrity (confirmation)
    qdoc = json.load(open(HERE / "eb2_questions.json"))["questions"]
    sel = json.load(open(WORK / "conf_selection.json"))
    con = sqlite3.connect(f"file:{WORK / 'conf-data' / 'docket.sqlite3'}?mode=ro&immutable=1", uri=True)
    chunks: dict[str, list[str]] = defaultdict(list)
    chash: dict[str, str] = {}
    for fp, t, h in con.execute("select ev.file_path, c.text, ev.content_hash from chunks c join evidence_versions ev on ev.id=c.evidence_version_id"):
        chunks[Path(fp).name.lower()].append(normalize_text(t))
        chash[Path(fp).name.lower()] = h
    integ = {"questions": len(qdoc), "span_not_in_gold_doc": [], "gold_doc_missing": [], "span_in_other_noncopy_docs": Counter(), "span_in_more_than_5_other": []}
    for q in qdoc:
        for s, d in q["gold"]:
            n = normalize_text(s)
            if base(d) not in chunks:
                integ["gold_doc_missing"].append(q["id"])
            elif not any(n in c for c in chunks[base(d)]):
                integ["span_not_in_gold_doc"].append(q["id"])
            others = {f for f, cs in chunks.items() if f not in {base(x) for x in q["gold_docs"]} and chash[f] != chash.get(base(d)) and any(n in c for c in cs)}
            integ["span_in_other_noncopy_docs"][len(others)] += 1
            if len(others) > 5:
                integ["span_in_more_than_5_other"].append(q["id"])
        # dup gold docs are byte-identical
        if q.get("duplicate_control") and q["style"] != "filename":
            hs = {chash.get(base(x)) for x in q["gold_docs"]}
            if len(hs) != 1:
                integ.setdefault("dup_gold_not_identical", []).append(q["id"])
    integ["span_in_other_noncopy_docs"] = dict(integ["span_in_other_noncopy_docs"])
    # independence: earlier targets recomputed from preserved manifests/selections
    earlier: set[str] = set()
    for p, key in ((EA3 / "selection.json", "targets"), (EA4 / "selection.json", "targets")):
        if p.exists():
            earlier |= set(json.load(open(p)).get(key, []))
    for mname in ("ea3_manifest.json", "ea4_manifest.json"):
        m = json.load(open(HERE / mname))
        earlier |= {q.get("contract") or Path(q["gold_docs"][0]).stem for q in m.get("questions", [])}
    e1dir = REPO / "evals" / "suites" / "external" / "cuad" / "corpus"
    e1 = {f.stem for f in e1dir.rglob("*.pdf")} if e1dir.exists() else set()
    conf_contracts = {q["contract"] for q in qdoc}
    integ["earlier_targets_recomputed"] = len(earlier)
    integ["confirmation_contracts_in_earlier_targets"] = sorted(conf_contracts & earlier)
    integ["confirmation_contracts_in_E_A1_library"] = sorted(conf_contracts & e1)
    comp = lambda s: s.split("_")[0].lower()  # noqa: E731
    integ["confirmation_company_overlap_with_earlier_targets"] = sorted({comp(c) for c in conf_contracts} & {comp(c) for c in earlier})
    integ["library_exposure_of_targets"] = sel["target_prior_library_exposure"]
    integ["families"] = sel["fam_companies"]
    # handle-uniqueness by construction (builder only emits a style when the handle is unique in the library)
    N["integrity"] = integ

    # ---------------- 7b. sensitivity: development gold expanded to byte-identical copies (E-A4 labels name only one copy)
    dcon = sqlite3.connect(f"file:{WORK / 'dev-data' / 'docket.sqlite3'}?mode=ro&immutable=1", uri=True)
    dh: dict[str, str] = {}
    for fp, ch in dcon.execute("select file_path, content_hash from evidence_versions"):
        dh[Path(fp).name.lower()] = ch
    grp: dict[str, list[str]] = defaultdict(list)
    for n_, c_ in dh.items():
        grp[c_].append(n_)
    exp_rows = []
    import copy
    for q in dev["questions"]:
        q2 = copy.deepcopy(q)
        extra = {t for g in q["gold_docs"] for t in grp.get(dh.get(base(g), ""), [])}
        q2["gold_docs"] = sorted({base(g) for g in q["gold_docs"]} | extra)
        q2["gold"] = [[sp, q2["gold_docs"][0]] for sp, _ in q["gold"]]
        row = {"id": q["id"], "contract": q.get("contract") or base(q["gold_docs"][0])}
        for arm in ARMS:
            row[f"{arm}_all12"] = score(q2, q["res"][arm]["pool"])["all12"]
        exp_rows.append(row)
    N["dev_identical_copy_gold_expansion"] = {"groups_with_copies": sum(1 for g in grp.values() if len(g) > 1)}
    for pair in (("A", "B"), ("A", "C")):
        p_ = paired(exp_rows, *pair)
        N["dev_identical_copy_gold_expansion"][pair[1]] = {k: p_[k] for k in ("base", "arm", "gained", "lost", "p", "p_cl")} | {"loss_ids": p_["loss_ids"]}


    # ---------------- 7c. clause-detection coverage and tag coverage (recomputed)
    det = {}
    for nm, d in (("conf", conf), ("dev", dev)):
        c = Counter()
        for q in d["questions"]:
            c[(q["phrasing"], bool(q["res"]["clause"]))] += 1
        det[nm] = {f"{ph}:{'detected' if v else 'undetected'}": n_ for (ph, v), n_ in sorted(c.items())}
    N["clause_detection"] = det
    CAT = {"Anti-Assignment": "anti_assignment", "Audit Rights": "audit_rights", "Exclusivity": "exclusivity", "Governing Law": "governing_law", "Insurance": "insurance",
           "Non-Compete": "non_compete", "Renewal Term": "renewal", "Termination For Convenience": "termination_for_convenience", "Expiration Date": "expiration",
           "Effective Date": "effective_date"}
    tg = {}
    chunk_info = {}
    for cid, fp, t in con.execute("select c.id, ev.file_path, c.text from chunks c join evidence_versions ev on ev.id=c.evidence_version_id"):
        chunk_info[cid] = (Path(fp).name.lower(), normalize_text(t))
    tags = defaultdict(set)
    for cid, ct in con.execute("select chunk_id, clause_type from kag_document_clauses"):
        tags[cid].add(ct)
    by_doc: dict[str, list[str]] = defaultdict(list)
    for cid, (f_, _) in chunk_info.items():
        by_doc[f_].append(cid)
    tot, hit = Counter(), Counter()
    for q in qdoc:
        ct = CAT.get(q["category"])
        if ct is None:
            continue
        sp = normalize_text(q["gold"][0][0])
        gcs = [cid for cid in by_doc[base(q["gold_docs"][0])] if sp in chunk_info[cid][1]]
        tot[q["category"]] += 1
        hit[q["category"]] += any(ct in tags[cid] for cid in gcs)
    N["tag_coverage_conf"] = {"questions": sum(tot.values()), "tagged": sum(hit.values()), "by_category": {k: f"{hit[k]}/{tot[k]}" for k in sorted(tot)}}


    # ---------------- 7d. eligibility of every returned chunk (vacuous when the library has only ACTIVE/READY single-version files; stated as such)
    from sqlalchemy import create_engine as _ce, text as _tx
    e_ = _ce(f"sqlite:///file:{WORK / 'conf-data' / 'docket.sqlite3'}?mode=ro&immutable=1&uri=true")
    with e_.connect() as c_:
        el_ = {r_[0] for r_ in c_.execute(_tx("select ev.id from evidence_versions ev join sources s on s.id=ev.source_id where s.status='ACTIVE' and ev.status='READY'"))}
        allv = {r_[0] for r_ in c_.execute(_tx("select id from evidence_versions"))}
        multi = c_.execute(_tx("select count(*) from (select source_id from evidence_versions group by source_id having count(*)>1)")).scalar_one()
    bad_ = sum(1 for q in conf["questions"] for a_ in ARMS for c in q["res"][a_]["pool"] if c["ver"] not in el_)
    N["eligibility_check_conf"] = {"returned_chunks_not_eligible": bad_, "versions": len(allv), "eligible": len(el_), "sources_with_multiple_versions": multi}

    # ---------------- 8. router heap (re-measured, CPU only, read-only copy of the confirmation index)
    from sqlalchemy import create_engine, text
    import eb2_router as R
    eng = create_engine(f"sqlite:///file:{WORK / 'conf-data' / 'docket.sqlite3'}?mode=ro&immutable=1&uri=true")
    with eng.connect() as c:
        elig = {r[0] for r in c.execute(text("select ev.id from evidence_versions ev join sources s on s.id=ev.source_id where s.status='ACTIVE' and ev.status='READY'"))}
    import resource
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    tracemalloc.start()
    t = time.perf_counter()
    ix = R.RouterIndex(eng, elig)
    build = time.perf_counter() - t
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    N["router_memory"] = {"docs": ix.n_docs, "build_s": build, "heap_retained_mb": cur / 2 ** 20, "heap_peak_mb": peak / 2 ** 20,
                          "rss_maxrss_growth_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 - rss0}
    # ---------------- 9. replay of the explicit-scope test for the ROUTER (routed versions inside the scope?) - deterministic, no embeddings
    rng = random.Random(7)
    vers = sorted(elig)
    qs = [q for q in conf["questions"]]
    outside, n_sc = 0, 0
    for q in rng.sample(qs, min(60, len(qs))):
        scope = set(rng.sample(vers, int(len(vers) * 0.6)))
        r = ix.route(q["question"], scope)
        n_sc += 1
        outside += sum(1 for v in r.version_ids if v not in scope)
    N["router_scope_replay"] = {"questions": n_sc, "routed_versions_outside_scope": outside,
                                "note": "eb2_collect.py initialises routed_outside_scope=0 but never updates it; this replay measures it"}
    json.dump(N, open(a.out, "w"), indent=1, default=str)
    print(json.dumps({k: N[k] for k in ("freeze", "csv_crosscheck_mismatches", "repeat_pass", "identity_conf", "wdp", "c_beyond_b", "router_memory", "router_scope_replay")}, indent=1, default=str))
    for arm in ("B", "C"):
        print(arm, {k: v[0] for k, v in crit[arm].items()})


if __name__ == "__main__":
    main()
