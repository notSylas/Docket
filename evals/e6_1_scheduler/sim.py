"""E6.1: offline routing simulation from recorded E6 outcomes (no model calls, CPU only).

Usage: python sim.py E6_ARCHIVE_DIR OUT_JSON

Inputs: replay_<config>.json (per-question latency, load time and plan timings from E6) and captured.json (route and
question text). Correctness labels below were written by the assistant that read each answer against the reference
(NOT an independent grader). Codes: C correct, P partial (omits a required qualifier), X wrong, R evidence lacked the
answer (retrieval failure). 'u' marks an unsupported claim recorded in E6 notes.
Routing features are computed from question text and the E5 route only, never from answers or labels."""

import json
import random
import re
import statistics as st
import sys
from pathlib import Path

ARCH = Path(sys.argv[1])
CAP = json.loads((ARCH / "captured.json").read_text())
REP = {c: json.loads((ARCH / f"replay_{c}.json").read_text()) for c in ("q14", "q14b", "q14nt", "q30", "g12", "g12b")}

GEN_Q = ["a01", "a02", "a06", "a07", "b01", "b03", "b04", "b05", "x01", "x02", "r09", "abs1"]
TABLE_Q = ["s01", "s03", "s10", "s11", "s02", "s06", "r07", "r08"]  # E5 executed on the deterministic table route
SEQ = [
    "a01",
    "a02",
    "a06",
    "a07",
    "b01",
    "b03",
    "b04",
    "b05",
    "s01",
    "s03",
    "s10",
    "s11",
    "s02",
    "s06",
    "r07",
    "r08",
    "r09",
    "x01",
    "x02",
    "abs1",
]  # E5 smoke order restricted to the 20 requests with recorded outcomes

# label per (config, qid); default C. Tuples: (code, unsupported_flag)
LAB = {c: {q: ("C", False) for q in GEN_Q} for c in REP}
for c in REP:
    LAB[c]["b04"] = ("R", False)
LAB["q14"]["b04"] = ("R", True)  # effective date presented as the term (E6 note)
LAB["q14"]["b05"] = ("C", True)  # absence claim about the other agreement (E6 note)
LAB["q14nt"]["a01"] = ("P", False)  # omits the ERISA exception
LAB["q30"]["a01"] = ("P", False)
LAB["q30"]["b03"] = ("C", True)  # inference that 'any reason' includes 'without cause' (E6 note, borderline)
PLAN_OK = {c: {q: True for q in REP[c]["plans"]} for c in REP}
for c in ("g12", "g12b"):
    PLAN_OK[c]["s10"] = False  # `lookup` proposed for a list question

STRAT = {"on": "q14", "off": "q14nt", "gem": "g12"}  # run A; run B swaps q14->q14b and g12->g12b
STRAT_B = {"on": "q14b", "off": "q14nt", "gem": "g12b"}
MODEL = {"on": "qwen", "off": "qwen", "gem": "gemma"}


def gen_latency(cfg, q):  # seconds with the model resident (Ollama load time removed)
    a = REP[cfg]["answers"][q]
    return a["wall_s"] - (a["load_duration"] or 0) / 1e9


def plan_latency(cfg, q):
    return REP[cfg]["plans"][q]["wall_s"] if q in REP[cfg]["plans"] else 1.0


# ---------------- pre-generation features (question text + E5 route only) ----------------
def features(q):
    c = CAP[q]
    text = c["question"]
    named = len(re.findall(r"\b(?:Agreement|Contract)\b", text))
    return {
        "route": c["route"],
        "executed": c["executed"],
        "n_named_docs": named if c["route"] != "table" else 0,
        "table_op": c["route"] == "table" and c["executed"] == "table",
        "list_shaped": bool(re.match(r"\s*(list|which)\b", text, re.IGNORECASE))
        or bool(re.search(r"\ball\b", text, re.IGNORECASE)),
        "route_unresolved_names": c["route"] == "text" and named >= 2,  # E1 could not map the named documents
        "comparison": bool(re.search(r"\bcompare\b|\band\b.*\bwhich\b|\bgoverns?\b.*\band\b", text, re.IGNORECASE)) or named >= 2,
    }


FEAT = {q: features(q) for q in SEQ + ["r03"]}
FEAT["r09"]["table_op"] = False  # post-fix: ambiguous PDF heading falls back to the text path (plan call still made)


def klass(f):  # coarse pre-generation class used by the profile table
    if f["table_op"]:
        return "table"
    if f["route_unresolved_names"]:
        return "gap"
    if f["n_named_docs"] >= 2:
        return "multi_doc"
    return "single_doc"


# ---------------- policies ----------------
def choose_r0(f):
    """Rules written BEFORE reading the per-question matrix, from E6 aggregate findings only:
    deterministic table path when it applies; single-document extraction -> fast model (gemma); anything involving
    two or more documents, or evidence that could not be resolved -> qwen think-on (unqualified for the fast model)."""
    k = klass(f)
    return {"table": "det", "single_doc": "gem", "multi_doc": "on", "gap": "on"}[k]


def run_policy(name, cfgmap, c_switch, seq, residency_aware=False):
    resident, total, switches, lat = None, 0.0, 0, {}
    out = {"codes": {}, "unsup": 0, "plan_bad": 0, "chosen": {}}
    for q in seq:
        f = FEAT[q]
        k = klass(f)
        t = 0.0
        pm = None
        # plan call (table questions, and r09 which plans then falls back)
        if k == "table" or q == "r09":
            if name == "on":
                pm = "on"
            elif name in ("off",):
                pm = "off"
            elif name == "gem":
                pm = "gem"
            else:  # adaptive: qwen think-off plans (10/10); residency-aware reuses gemma unless the question is list-shaped
                pm = "off"
                if residency_aware and resident == "gemma" and not f["list_shaped"]:
                    pm = "gem"
            if MODEL[pm] != resident:
                if resident is not None:
                    t += c_switch
                    switches += 1
                resident = MODEL[pm]
            cfg = cfgmap[pm]
            t += plan_latency(cfg, q)
            if not PLAN_OK[cfg].get(q, True):
                out["plan_bad"] += 1
        if k == "table":
            out["codes"][q] = ("C" if PLAN_OK[cfgmap[pm]].get(q, True) else "X", False)
            out["chosen"][q] = "det"
            lat[q] = t
            total += t
            continue
        # generation strategy
        if name in ("on", "off", "gem"):
            s = name
        else:
            s = choose_r0(f)
            if residency_aware and s != "on" and resident == "qwen":
                # fast model is only worth a switch if the latency saved beats the switch cost (single-request break-even);
                # otherwise stay on the resident model with its think setting that is qualified (think-on).
                saved = gen_latency(cfgmap["on"], q) - gen_latency(cfgmap["gem"], q)
                if saved <= c_switch:
                    s = "on"
        cfg = cfgmap[s]
        if MODEL[s] != resident:
            if resident is not None:
                t += c_switch
                switches += 1
            resident = MODEL[s]
        t += gen_latency(cfg, q)
        out["codes"][q] = LAB[cfg][q]
        out["chosen"][q] = s
        lat[q] = t
        total += t
    out.update(total=total, switches=switches, lat=lat)
    return out


def score(o, oracle_codes):
    codes = o["codes"]
    rank = {"C": 3, "P": 2, "R": 0, "X": 0}
    gen = [q for q in GEN_Q if q in codes]
    correct = sum(codes[q][0] == "C" for q in codes)
    unsup = sum(codes[q][1] for q in codes)
    compl = st.mean({"C": 1, "P": 0.5, "R": 0, "X": 0}[codes[q][0]] for q in gen)
    mistakes = sum(rank[codes[q][0]] < rank[oracle_codes[q]] for q in gen)  # worse than the best strategy available
    return {
        "fully_correct_of_20": correct,
        "unsupported": unsup,
        "completeness_gen12": round(compl, 3),
        "plan_incorrect": o["plan_bad"],
        "routing_mistakes": mistakes,
        "switches": o["switches"],
        "total_latency_s": round(o["total"], 1),
        "median_request_s": round(st.median(o["lat"].values()), 2),
    }


def oracle(cfgmap):
    codes, tot, lat = {}, 0.0, {}
    for q in SEQ:
        if q in TABLE_Q:
            codes[q] = "C"
            l = min(plan_latency(cfgmap[s], q) for s in cfgmap)  # fastest plan (not necessarily correct plan)
            l = min(plan_latency(cfgmap[s], q) for s in cfgmap if PLAN_OK[cfgmap[s]].get(q, True))
        else:
            best = [(gen_latency(cfgmap[s], q), s) for s in cfgmap if LAB[cfgmap[s]][q][0] == "C"]
            if best:
                l, _ = min(best)
                codes[q] = "C"
            else:
                pc = [LAB[cfgmap[s]][q][0] for s in cfgmap]
                codes[q] = "P" if "P" in pc else "R"
                l = min(gen_latency(cfgmap[s], q) for s in cfgmap)
            if q == "r09":
                l += min(plan_latency(cfgmap[s], q) for s in cfgmap)
        lat[q] = l
        tot += l
    return codes, {
        "fully_correct_of_20": sum(v == "C" for v in codes.values()),
        "total_latency_s_no_switch_cost": round(tot, 1),
        "median_request_s": round(st.median(lat.values()), 2),
    }


def main():
    result = {}
    for runname, cfgmap in (("runA", STRAT), ("runB", STRAT_B)):
        ocodes, osum = oracle(cfgmap)
        result[runname] = {"oracle": osum}
        for c_switch in (1.8, 7.5):
            rows = {}
            for pname, ra in (
                ("qwen_on", ("on", False)),
                ("qwen_off", ("off", False)),
                ("gemma", ("gem", False)),
                ("adaptive_R0", ("adapt", False)),
                ("adaptive_R0_residency", ("adapt", True)),
            ):
                o = run_policy(ra[0], cfgmap, c_switch, SEQ, ra[1])
                rows[pname] = score(o, ocodes)
                rows[pname]["chosen_gen"] = {q: o["chosen"][q] for q in GEN_Q}
            result[runname][f"dev_order_switch{c_switch}"] = rows
            # mixed workload: 500 seeded shuffles
            rnd = random.Random(7)
            agg = {p: {"lat": [], "sw": []} for p in rows}
            for _ in range(500):
                seq = SEQ[:]
                rnd.shuffle(seq)
                for pname, ra in (
                    ("qwen_on", ("on", False)),
                    ("qwen_off", ("off", False)),
                    ("gemma", ("gem", False)),
                    ("adaptive_R0", ("adapt", False)),
                    ("adaptive_R0_residency", ("adapt", True)),
                ):
                    o = run_policy(ra[0], cfgmap, c_switch, seq, ra[1])
                    agg[pname]["lat"].append(o["total"])
                    agg[pname]["sw"].append(o["switches"])
            result[runname][f"mixed500_switch{c_switch}"] = {
                p: {
                    "mean_total_s": round(st.mean(v["lat"]), 1),
                    "p5_p95_s": [round(sorted(v["lat"])[25], 1), round(sorted(v["lat"])[475], 1)],
                    "mean_switches": round(st.mean(v["sw"]), 1),
                }
                for p, v in agg.items()
            }
    # leave-one-question-out check of a data-driven profile rule
    loo = {}
    for runname, cfgmap in (("runA", STRAT), ("runB", STRAT_B)):
        hits, rows = 0, {}
        single = [q for q in GEN_Q if klass(FEAT[q]) == "single_doc"]
        multi = [q for q in GEN_Q if klass(FEAT[q]) == "multi_doc"]
        for held in single + multi:
            peers = [q for q in (single if held in single else multi) if q != held]
            # cheapest strategy (by median latency) with zero failures among class peers (evidence-failure questions excluded)
            ok = [s for s in ("gem", "off", "on") if all(LAB[cfgmap[s]][q][0] == "C" for q in peers) and len(peers) >= 2]
            pick = min(ok, key=lambda s: st.median(gen_latency(cfgmap[s], q) for q in peers)) if ok else "on"
            rows[held] = (pick, LAB[cfgmap[pick]][held][0])
            hits += LAB[cfgmap[pick]][held][0] == "C"
        loo[runname] = {"n": len(rows), "correct": hits, "picks": rows}
    result["leave_one_out"] = loo
    result["features"] = {q: {**FEAT[q], "class": klass(FEAT[q])} for q in SEQ}
    Path(sys.argv[2]).write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
