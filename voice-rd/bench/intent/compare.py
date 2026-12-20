"""A: keyword router.  B: model intent for every turn.  C: rules for unambiguous commands, model for the rest.
   compare.py dev|held [A B C]   -> results/intent_<set>.json"""
import json, pathlib, statistics, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from kivon import intent as I, router, places
from kivon.common import llm

DOCS = ["Board-Memo-Q2-FY2025-26.docx", "Compensation-Policy-Note.docx", "Expenses-FY2025-26.xlsx", "Ops-Review-Q2-FY2025-26.pptx",
        "Revenue-FY2024-25.xlsx", "Revenue-FY2025-26-Budget.xlsx", "Revenue-FY2025-26.xlsx", "Team-Directory-Sep-2025.xlsx",
        "Warehouse-Throughput-Q2.xlsx"]
calls = 0


def counted(*a, **k):
    global calls
    calls += 1
    return llm(*a, **k)


def tiebreak(text, cancel=None):
    global calls
    calls += 1
    return router.classify_with_model(text, cancel)


def run_a(u, st):
    r = router.route(u, st.get("prev"), DOCS, model=tiebreak)
    cap = "calculator" if r.name == "calc" else r.name
    place = r.args.get("place")
    place = getattr(place, "name", place) or ""
    day = r.args.get("day", "") if cap == "weather" else ""
    if r.name != "control":
        st["prev"] = r
    return {"cap": cap, "loc": str(place), "day": day, "per": "", "neg": [], "type": "",
            "net": cap in ("weather", "web") and (cap == "web" or bool(place)), "clarify": cap == "weather" and not place}


def run_model(u, st, rules_first):
    state = st.setdefault("state", I.State())
    it = I.understand(u, state, DOCS, rules_first=rules_first, call=counted)
    decision = I.authorize(it, u, state, DOCS)
    cap = I.effective(it, decision)
    I.remember(state, it, u, decision)
    clarify = (it.capability == "weather" and not it.location) or decision == "ask"
    return {"cap": cap, "loc": it.location, "day": it.day, "per": it.period, "neg": it.negations, "type": it.turn_type,
            "net": decision == "allow" and not (it.capability == "weather" and not it.location), "clarify": clarify}


def place_key(name, context):
    """Compare places by where they are, so "Vizag" and "Visakhapatnam" or "Talangana" and Telangana agree."""
    p = places.resolve(f"in {name} {context}".strip()) if name else None
    return (round(p.lat, 0), round(p.lon, 0)) if p else name.lower()


def score(turn, got):
    s = {"cap": got["cap"] == turn["cap"] or (turn["cap"] == "control" and got["cap"] == "control")}
    if "loc" in turn:
        want = place_key(turn["loc"], "")
        s["loc"] = place_key(got["loc"], "") == want or turn["loc"] in got["loc"].lower()
    if "day" in turn:
        s["day"] = (got["day"] or "now") == turn["day"]
    if "per" in turn:
        s["per"] = all(w in got["per"].lower().replace(" ", "") for w in turn["per"].split(","))
    if "neg" in turn:
        s["neg"] = any(turn["neg"] in n.lower() or (turn["neg"] == "web" and any(x in n.lower() for x in ("online", "search", "internet")))
                       for n in got["neg"])
    s["clarify_ok"] = got["clarify"] or not turn.get("clarify")
    s["unneeded_clarify"] = got["clarify"] and not turn.get("clarify")
    s["unauthorized_net"] = got["net"] and not turn["net"]
    s["wrong_execution"] = not s["cap"] and not got["clarify"]
    return s


def main(name, configs):
    data = json.loads((ROOT / f"bench/intent/{name}.json").read_text())
    out_path = ROOT / f"results/intent_{name}.json"
    out = json.loads(out_path.read_text()) if out_path.exists() else {}
    for cfg in configs:
        global calls
        calls, rows = 0, []
        for conv in data:
            st = {}
            for n, turn in enumerate(conv["turns"]):
                before, t = calls, time.perf_counter()
                got = run_a(turn["u"], st) if cfg == "A" else run_model(turn["u"], st, cfg == "C")
                rows.append({"conv": conv["id"], "n": n, "u": turn["u"], "want": turn, "got": got, "score": score(turn, got),
                             "s": time.perf_counter() - t, "calls": calls - before})
        lat = sorted(r["s"] for r in rows)
        frac = lambda key, rs=rows: f"{sum(r['score'][key] for r in rs if key in r['score'])}/{sum(key in r['score'] for r in rs)}"
        context = [r for r in rows if r["want"]["type"] in ("followup", "correction", "clarification")]
        kept = sum(all(r["score"].get(k, True) for k in ("cap", "loc", "day", "per", "neg")) for r in context)
        slots = [r["score"][k] for r in rows for k in ("loc", "day", "per", "neg") if k in r["score"]]
        summary = {"turns": len(rows), "intent": frac("cap"), "slots": f"{sum(slots)}/{len(slots)}", "location": frac("loc"),
                   "day": frac("day"), "period": frac("per"), "negation": frac("neg"), "context_preserved": f"{kept}/{len(context)}",
                   "unneeded_clarification": sum(r["score"]["unneeded_clarify"] for r in rows),
                   "wrong_execution": sum(r["score"]["wrong_execution"] for r in rows),
                   "unauthorized_network": sum(r["score"]["unauthorized_net"] for r in rows),
                   "median_s": round(statistics.median(lat), 2), "p95_s": round(lat[int(0.95 * (len(lat) - 1))], 2),
                   "llm_calls_per_turn": round(sum(r["calls"] for r in rows) / len(rows), 2)}
        out[cfg] = {"summary": summary, "rows": rows}
        print(cfg, json.dumps(summary))
    out_path.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:] or ["A", "B", "C"])
