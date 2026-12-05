"""Summarise the H2-A variant runs (reads results/h2a_*.jsonl, prints a table; no model calls)."""
import json, statistics
R = "results/"
CASES12 = "f02 f03 f05 f06 f07 f08 f09 f10 f12 f20 f22 f23".split()
def load(p): return {r["id"]: r for r in map(json.loads, open(R + p))}
def pick(path, variant): return {r["id"]: r for r in map(json.loads, open(R + path)) if r["variant"] == variant}
runs = {
    "V0 H1 off (recorded raws, replay)": pick("h2a_replay.jsonl", "V0"),
    "V1 H1 only (recorded raws, replay)": pick("h2a_replay.jsonl", "V1"),
    "V2 H1 + typed schema (live, 12 new calls)": load("h2a_live_V2.jsonl"),
    "V3 V2 + grounding/units (replay of V2 raws)": load("h2a_replay_V3_on_V2.jsonl"),
}
def row(name, d, ids):
    rs = [d[i] for i in ids if i in d]
    n = len(rs)
    s = lambda f: sum(1 for r in rs if f(r))  # noqa: E731
    lat = [r["seconds"] for r in rs if r["mode"] == "live"]
    return (name, n, s(lambda r: r["structurally_valid"]), s(lambda r: r["semantic_correct"]), s(lambda r: r["status"] == "answered"),
            s(lambda r: r["answer_correct"]), s(lambda r: r["false_refusal"]), s(lambda r: r["confident_wrong"]),
            s(lambda r: r["provenance_ok"]), s(lambda r: r["unit"] not in (None, "no stated unit") and r["answer_correct"]),
            sum(len(r["reads_outside_scope"]) for r in rs), round(statistics.median(lat), 2) if lat else "-")
hdr = ("variant", "n", "struct valid", "semantic ok", "answered", "exact answer", "false refusal", "confident wrong", "provenance",
       "unit on correct", "reads outside", "median s")
print(" | ".join(hdr))
for name, d in runs.items():
    print(" | ".join(map(str, row(name, d, CASES12))))
print("\nper case (S=semantic, A=answer correct):")
for cid in CASES12 + ["f04", "f16"]:
    print(cid, *(f"{k[:2]}:{'S' if v[cid]['semantic_correct'] else '-'}{'A' if v[cid]['answer_correct'] else '-'}/{v[cid]['status'][:4]}" if cid in v else f"{k[:2]}:na" for k, v in runs.items()))
lat = [r["seconds"] for r in load("h2a_live_V2.jsonl").values()]
ms = [r["model_seconds"] for r in load("h2a_live_V2.jsonl").values()]
print("\nV2 live latency (14 calls) total s: median", round(statistics.median(lat), 2), "max", max(lat), "| model-only median", round(statistics.median(ms), 2))
