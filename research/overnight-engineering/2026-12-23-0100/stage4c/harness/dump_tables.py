import os, sys, json
from ctx import *
setup()
from docket.interfaces.cli.context import AppContext
ctx = AppContext()
eng, allowed, recs, byname = tables_engine(ctx)
want = sys.argv[1:]
recs = list(recs.values()) if isinstance(recs, dict) else recs
for r in recs:
    name = (r.get("identity") or {}).get("file_name")
    if name in want or not want:
        for t in r["tables"]:
            print("==", name, t["id"], {k: t.get(k) for k in ("header_basis","context_scope","answer_status")}, "cols", [c.get("name") if isinstance(c,dict) else c for c in t.get("columns", [])][:8])
            print("  preamble", json.dumps(t.get("preamble"))[:500]); print("  rows", json.dumps(t.get("rows", [])[:3], default=str)[:400])
print(sorted((r.get("identity") or {}).get("file_name") for r in recs if r.get("tables")))
