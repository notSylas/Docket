"""Summarise the M-B1 post-fix DEVELOPMENT replay (mb1_replay.py dev/dups/rss outputs). Development evidence only."""
from __future__ import annotations

import csv
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = Path(os.environ.get("MB1_WORK", str(Path.home() / "docket-mb1")))


def mcnemar_exact(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * p)


def clustered_signflip(net_by_cluster: list[int], reps: int = 20000, seed: int = 1) -> float:
    obs = abs(sum(net_by_cluster))
    nz = [x for x in net_by_cluster if x]
    if not nz:
        return 1.0
    if len(nz) <= 16:
        cnt = 0
        for m in range(2**len(nz)):
            s = sum(x if (m >> i) & 1 else -x for i, x in enumerate(nz))
            cnt += abs(s) >= obs
        return cnt / 2**len(nz)
    rng = random.Random(seed)
    cnt = sum(abs(sum(x if rng.random() < .5 else -x for x in nz)) >= obs for _ in range(reps))
    return (cnt + 1) / (reps + 1)


def dev(path: Path) -> dict:
    r = json.load(open(path))
    qs = r["questions"]
    out = {"n": len(qs)}
    ok = lambda q, f: bool(q[f]["metrics"]["all@12"])
    a = sum(ok(q, "off") for q in qs); b = sum(ok(q, "on") for q in qs)
    gains = [q for q in qs if ok(q, "on") and not ok(q, "off")]
    loss = [q for q in qs if ok(q, "off") and not ok(q, "on")]
    out.update(A_flag_off=a, B_flag_on=b, gained=len(gains), lost=len(loss), p_exact=mcnemar_exact(len(gains), len(loss)))
    cl = defaultdict(int)
    for q in gains: cl[q["id"].split("-")[1:][-1] if False else q["id"].rsplit("-", 1)[0].split("-", 2)[-1]] += 1
    byc = defaultdict(int)
    for q in qs:
        c = q["id"].rsplit("-", 1)[0].split("-", 2)[-1]            # contract key (company part of the id)
        byc[c] += int(ok(q, "on")) - int(ok(q, "off"))
    out["p_clustered"] = clustered_signflip(list(byc.values()))
    by = defaultdict(lambda: [0, 0, 0, 0])
    for q in qs:
        k = q.get("style", "?"); by[k][0] += 1; by[k][1] += ok(q, "off"); by[k][2] += ok(q, "on")
    out["by_style"] = {k: {"n": v[0], "off": v[1], "on": v[2]} for k, v in by.items()}
    ph = defaultdict(lambda: [0, 0, 0])
    for q in qs:
        k = q.get("phrasing", "?"); ph[k][0] += 1; ph[k][1] += ok(q, "off"); ph[k][2] += ok(q, "on")
    out["by_phrasing"] = {k: {"n": v[0], "off": v[1], "on": v[2]} for k, v in ph.items()}
    # identity
    ident = Counter()
    wrong = []
    for q in qs:
        t = q["on"]["trace"]
        gd = set(q["gold_docs"])
        if t is None:
            ident["explicit_or_skipped"] += 1
        elif not t.get("n_versions"):
            ident["inactive:" + t["reason"]] += 1
        else:
            names = set(x.lower() for x in q["on"].get("routed_names", []))
            sh = set(x.lower() for x in q["on"].get("shadow_names", []))
            if gd & names:
                ident["routed_correct"] += 1
            elif gd & sh:
                ident["routed_correct_via_identical_copy"] += 1
            else:
                ident["routed_wrong"] += 1
                wrong.append(q["id"])
    out["identity"] = dict(ident); out["wrong_routes"] = wrong
    # wrong-document promotion: gold doc chunk count in top12 vs off, non-gold from routed docs
    prom = 0
    for q in qs:
        t = q["on"]["trace"]
        if not t or not t.get("n_versions"): continue
        gd = set(q["gold_docs"])
        new = [s for s in q["on"]["top12_src"] if s not in set(q["off"]["top12_src"])]
        prom += sum(1 for s in q["on"]["top12_src"] if Path(s).name.lower() not in gd) - sum(1 for s in q["off"]["top12_src"] if Path(s).name.lower() not in gd) > 0
    out["questions_with_more_nongold_in_top12_after_routing"] = prom
    lat = sorted(q["on"]["time"]["leg_s"] for q in qs if q["on"]["trace"] and q["on"]["trace"].get("n_versions"))
    lat_none = sorted(q["on"]["time"]["leg_s"] for q in qs if q["on"]["trace"] and not q["on"]["trace"].get("n_versions"))
    out["leg_s_routed_p50_p95"] = [lat[len(lat) // 2], lat[int(len(lat) * .95) - 1]] if lat else None
    out["leg_s_inactive_p50"] = lat_none[len(lat_none) // 2] if lat_none else None
    out["losses"] = [(q["id"], q["on"]["trace"] and q["on"]["trace"]["reason"]) for q in loss]
    out["gains_by_style"] = dict(Counter(q.get("style") for q in gains))
    out["losses_by_style"] = dict(Counter(q.get("style") for q in loss))
    return out


if __name__ == "__main__":
    print(json.dumps(dev(WORK / "out" / "dev.json"), indent=1, default=str))
