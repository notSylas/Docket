"""Recovery diagnosis without any generation: route decision, retrieved documents, tables offered to the planner.
  PY -I trace_route.py WORK id..."""
import json, sys
from collections import Counter
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import devsetup
h = devsetup.setup(sys.argv[1])
spec = {q["id"]: q for q in json.loads((HERE.parent / "dqc1" / "spec.json").read_text())["questions"]}
ctx, counter = h.make_context()
svc = h.build_services(ctx, ["dqc1"])["dqc1"]
from docket.intelligence.tables.query import TableQuery
seen = {}
import os
LIVE = os.environ.get("TRACE_LIVE") == "1"
_real = TableQuery._plan_call
def fake_plan(self, question, candidates):
    seen["tables"] = [(c[1]["identity"]["file_name"], c[2]["id"], len(c[2]["rows"])) for c in candidates]
    if os.environ.get("TRACE_PROMPT"):
        from docket.intelligence.tables.query import describe
        for n,(v,r,t) in enumerate(candidates,1): print(describe(f"T{n}", r, t, question)[:int(os.environ["TRACE_PROMPT"])])
    return _real(self, question, candidates) if LIVE else '{"operation":"none"}'
TableQuery._plan_call = fake_plan
class Stop(Exception): pass
def no_text(*a, **k): raise Stop()
svc._ask_fast = no_text; svc._ask_agent = no_text
for i in sys.argv[2:]:
    q = spec[i]["question"]; seen.clear()
    ranked = svc._hybrid(q, None, None)
    docs = Counter(ctx.resolver.resolve(r.chunk_id).source_display_name.rsplit("/", 1)[-1] for r in ranked)
    try:
        r = svc.ask(q); tq = r.table_query or {}; u = r.unified or {}
    except Stop:
        tq, u = {}, {"route": "text-path reached"}
    print(i, "| route", u.get("route"), "executed", u.get("executed"), u.get("reason"), "| table", tq.get("status"), (tq.get("refusal") or {}).get("code"))
    print("   expected docs:", spec[i]["docs"]); print("   retrieved:", dict(docs)); print("   tables offered:", seen.get("tables"))
    if LIVE: print("   plan_raw:", str(tq.get("plan_raw"))[:600]); print("   refusal:", tq.get("refusal"))
    print("   generative calls:", counter.snapshot()["gen_calls"])
