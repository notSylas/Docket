"""Run the FROZEN build's citation audit (read-only source tree on PYTHONPATH) over jobs written by case_traces.py."""
import json
import sys
from types import SimpleNamespace

from docket.services.query import citation_audit

jobs = json.load(open(sys.argv[1]))
out = {}
for qid, j in jobs.items():
    cited = [SimpleNamespace(**c) for c in j["cited"]]
    try:
        rec = citation_audit.audit(j["answer"], cited, allowed_version_ids=set(j["allowed"]), unresolved=j["unresolved"], question=j["question"],
                                   abstained=j["abstained"], retrieved=[tuple(x) for x in j["retrieved"]])
        out[qid] = sorted({v["code"] for v in rec["violations"]})
    except Exception as exc:  # noqa: BLE001
        out[qid] = f"error: {type(exc).__name__}"
json.dump(out, open(sys.argv[2], "w"))
