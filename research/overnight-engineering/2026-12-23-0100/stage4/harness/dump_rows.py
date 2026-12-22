import sys
from ctx import *
setup()
from docket.interfaces.cli.context import AppContext
ctx = AppContext(); eng, allowed, recs, byname = tables_engine(ctx)
recs = list(recs.values()) if isinstance(recs, dict) else recs
for r in recs:
    if r["identity"]["file_name"] in sys.argv[1:]:
        for t in r["tables"]:
            print("==", r["identity"]["file_name"], t["id"])
            for row in t["rows"]: print("  ", [c["value"] for c in row["cells"]])
