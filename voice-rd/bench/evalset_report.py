"""Grade one trace of the second set: evalset_report.py TRACE.json. Only the table path is run; a question that falls
back to the text answer is counted apart (that answer is not generated)."""
import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tools"))
from docket_parity import graded
cases = {c["id"]: c for c in json.loads((ROOT / "evalset/cases.json").read_text())}
groups = {}
for i, r in json.loads((ROOT / sys.argv[1]).read_text()).items():
    if r.get("error"):
        g = "error"
    elif r.get("stopped"):
        g = "text path (not run)"
    elif r["abstained"]:
        g = "right refusal" if not cases[i]["answerable"] else "false refusal"
    else:
        g = "right answer" if cases[i]["answerable"] and graded(cases[i], r) else "WRONG or incomplete"
    groups.setdefault(g, []).append(i)
for g, ids in sorted(groups.items()):
    print(f"{g}: {len(ids)}", " ".join(ids))
