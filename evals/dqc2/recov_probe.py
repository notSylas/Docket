"""Recovery probe: ask through QueryService.ask on a scratch library and print the planner's plan and refusal (live, counted)."""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
def main():
    work, out, ids = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
    import devsetup
    harness = devsetup.setup(work)
    ctx, counter = harness.make_context()
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    for i in ids:
        item = harness.ITEMS[i]
        counter.reset(); t = time.time()
        r = svc.ask(item["question"])
        snap = counter.snapshot()
        tq = r.table_query or {}
        row = {"id": i, "answer": r.answer, "abstained": r.abstained, "table_query": tq, "gen_calls": snap["gen_calls"], "seconds": round(time.time() - t, 1)}
        with out.open("a") as f: f.write(json.dumps(row, default=str) + "\n")
        print(i, "calls", snap["gen_calls"], "|", tq.get("status"), tq.get("outcome"), json.dumps(tq.get("refusal"), default=str)[:300], "\n  plan:", json.dumps(tq.get("plan"), default=str)[:700], "\n  ", (r.answer or "")[:200].replace("\n"," | "), flush=True)
main()
