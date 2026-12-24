"""E6.2 coverage guard: ask the given E5-smoke question ids (plus m1/amb1) with the guard off then on.
Usage: DOCKET_DATA_DIR=<scratch copy of a library> python run_guard.py OUT.jsonl b04 b01 ...
The library must be a scratch copy: the script refuses a path that does not contain \"scratch\"."""
import json
import os
import sys
import time

from docket.core.config import Settings
from docket.interfaces.cli.context import AppContext
from docket.intelligence.query.service import QueryService

assert "scratch" in os.environ["DOCKET_DATA_DIR"], "use a scratch copy of the library"
ctx=AppContext(); spec={q["id"]:q["question"] for q in json.load(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), "..", "e5_unified_smoke", "spec.json")))["questions"]}
spec["m1"]="Compare the liability cap in the Maintenance and Support Agreement with Converge, Inc. and the Gas Transportation Agreement with Tennessee Gas Pipeline Company."
spec["amb1"]="What is the governing law of the Sponsorship Agreement?"
ids=sys.argv[2:]; out=open(sys.argv[1],"a")
for guard in (False,True):
    svc=QueryService(engine=ctx.engine,table=ctx.vector_writer.table,gateway=ctx.gateway,resolver=ctx.resolver,settings=Settings(unified_engine_enabled=True,coverage_guard_enabled=guard),manifest_guard=ctx.index_manifest_guard)
    for i in ids:
        t=time.time(); r=svc.ask(spec[i]); dt=time.time()-t
        out.write(json.dumps({"id":i,"guard":guard,"secs":round(dt,1),"abstained":r.abstained,"answer":r.answer,"citations":[c.citation_label for c in r.citations],"warnings":r.validation_warnings,"unified":r.unified},default=str)+"\n"); out.flush()
        print(i,guard,round(dt,1),flush=True)
