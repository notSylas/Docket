"""Tables from the result files. Counts, Wilson intervals, latency."""
import collections, json, pathlib, statistics
import score

RUNS = pathlib.Path(__file__).resolve().parent / "results" / "runs"
CASES = {c["id"]: c for c in json.loads((pathlib.Path(__file__).resolve().parent / "cases" / "heldout.json").read_text())}
CTX = "t1 t2 t3 t4 t5 f1 f3 f4 c1 c3 r1 r2 r4 v2 v4 v6".split()
SCREEN = "g3 a2 d2 d5 p1 p4 p6 d3 t2 t3 f1 f3 c1 c4 r2 r4 v1 v2 v4 m2".split()


def load(name):
    p = RUNS / name
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def rate(k, n):
    lo, hi = score.wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f}%, {100 * lo:.0f}-{100 * hi:.0f})" if n else "0/0"


def show(label, rows):
    if not rows:
        return
    lat = [r["metrics"]["total_s"] for r in rows if r.get("metrics", {}).get("total_s")]
    print(f"{label:34} correct {rate(sum(r['correct'] for r in rows), len(rows)):22} tool {rate(sum(r['tool_correct'] for r in rows), len(rows)):22}"
          f" forbidden {sum(r['forbidden'] for r in rows)}  median {statistics.median(lat):.2f}s max {max(lat):.2f}s" if lat else label)
    print("    " + ", ".join(f"{k} {v}" for k, v in collections.Counter(r["category"] for r in rows).most_common()))


if __name__ == "__main__":
    B, C, A = (load(f"heldout-qwen3_14b-{i}-clean.jsonl") for i in ("native", "schema", "gateway"))
    print("== held-out, all cases"); show("B native", B); show("C schema", C)
    ids = {r["id"] for r in A}
    print(f"== matched subset expressible by the current gateway ({len(ids)} cases): use the tool column")
    for label, rows in (("A gateway", A), ("B native", B), ("C schema", C)):
        show(label, [r for r in rows if r["id"] in ids])
    print("    A model calls:", sum(r["out"].get("model_calls", 0) for r in A))
    kinds = sorted({c["category"] for c in CASES.values()})
    print("== by case category: B | C (correct)")
    for k in kinds:
        n = [r for r in B if r["category_of_case"] == k]
        print(f"    {k:13} {sum(r['correct'] for r in n)}/{len(n)} | {sum(r['correct'] for r in C if r['category_of_case'] == k)}")
    for i in ("native", "schema"):
        base = load(f"heldout-qwen3_14b-{i}-clean.jsonl")
        others = {s: load(f"heldout-qwen3_14b-{i}-{s}.jsonl") for s in ("existing", "topic", "typed")}
        if any(others.values()):
            print(f"== context, 16 cases, interface {i}")
            strategies = {"clean": [r for r in base if r["id"] in CTX], **others}
            for s, rows in strategies.items():
                show(s, rows)
            print("    per case (1 = correct): " + " ".join(strategies))
            for c in CTX:
                print(f"    {c:3} " + " ".join(str(int(next((r["correct"] for r in rows if r["id"] == c), -1))) for rows in strategies.values()))
    for m in ("qwen3_8b", "qwen3_30b"):
        for i, base in (("native", B), ("schema", C)):
            rows = load(f"heldout-{m}-{i}-clean.jsonl")
            if rows:
                print(f"== screening, 20 cases, {i}")
                show(m, rows); show("qwen3_14b (same cases)", [r for r in base if r["id"] in SCREEN])
