"""Measure the meaning-based memory candidates on the real embedding model (no generations).
usage: python3 retrieval.py set.json   — prints the best similarity per ask, then recall and wrong matches by threshold."""
import json, sys, urllib.request

ASK = "Instruct: Given a question or remark, retrieve the saved note that answers it\nQuery: "
data = json.load(open(sys.argv[1]))


def embed(texts):
    body = json.dumps({"model": "qwen3-embedding:0.6b", "input": texts}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/embed", body, {"Content-Type": "application/json"})
    out = json.load(urllib.request.urlopen(req, timeout=120))["embeddings"]
    return [[x / sum(y * y for y in v) ** 0.5 for x in v] for v in out]


facts = embed(data["facts"])
asks = embed([ASK + a for a, _ in data["asks"]])
rows = []
for (text, want), q in zip(data["asks"], asks):
    scored = sorted(((sum(a * b for a, b in zip(q, f)), i) for i, f in enumerate(facts)), reverse=True)
    rows.append((text, want, scored))
    print(f"{scored[0][0]:.3f} best={scored[0][1]} want={want}  {text}")
for near in (0.35, 0.40, 0.45, 0.50, 0.55, 0.60):
    got = [(w, [i for s, i in sc[:3] if s >= near and s >= sc[0][0] - 0.08]) for _, w, sc in rows]
    print(f"near={near:.2f} recall={sum(w in g for w, g in got if w is not None)}/{sum(w is not None for w, _ in got)}"
          f" unrelated_matched={sum(bool(g) for w, g in got if w is None)}/{sum(w is None for w, _ in got)}"
          f" extra_candidates={sum(len([i for i in g if i != w]) for w, g in got if w is not None)}")
