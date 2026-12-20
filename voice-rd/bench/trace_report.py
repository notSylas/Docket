"""Grade a trace of the first development set: trace_report.py TRACE.json"""
import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tools"))
from docket_parity import graded
cases = {c["id"]: c for c in json.loads((ROOT / "data/parity/cases.json").read_text())}
groups = {}
for i, r in json.loads((ROOT / sys.argv[1]).read_text()).items():
    g = "error" if r.get("error") else "text path (not run)" if r.get("stopped") else "refused" if r["abstained"] else "right" if graded(cases[i], r) else "WRONG"
    groups.setdefault(g, []).append(i)
for g, ids in sorted(groups.items()):
    print(f"{g}: {len(ids)}", " ".join(ids))
