"""Replay recorded TEXT answers through the production path (no model call): text_replay.py TRACE.json"""
import json, os, pathlib, sys
sys.path.append(str(pathlib.Path(__file__).resolve().parent))
os.environ["TRACE_FLAGS"] = os.environ.get("REPLAY_FLAGS", "")  # table_trace sets the DOCKET_ variables from it
from table_trace import CASES, ROOT, service
from table_replay import Scripted
sys.path.append(str(ROOT / "tools"))
from docket_parity import graded

svc = service()
real = svc._gateway
cases = {c["id"]: c for c in json.loads(CASES.read_text())}
for i, r in json.loads((ROOT / sys.argv[1]).read_text()).items():
    calls = {c["kind"]: c.get("raw") for c in r["calls"]}
    if "text" not in calls:
        continue
    svc._gateway = Scripted(real, lambda p, c=calls: c.get("planner") or '{"operation": "none"}', calls.get("rewrite"))
    svc._gateway.generate = lambda *, system, prompt, _g=svc._gateway, _c=calls, **o: _c["text"] if system.startswith("You are a careful assistant") else type(_g).generate(_g, system=system, prompt=prompt, **o)
    res = svc.ask(cases[i]["question"])
    now = {"answer": res.answer, "abstained": res.abstained}
    print(i, "abstain" if res.abstained else "answer", "PASS" if graded(cases[i], now) else "FAIL", "changed" if res.abstained != r["abstained"] else "")
