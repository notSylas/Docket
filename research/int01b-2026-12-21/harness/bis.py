from harness import *
from oracles import ORACLE
for q in ("a072","a075"):
    r=ask(q,mode="oracle",plan=ORACLE[q])
    print(q, r.get("table_status"), (r.get("refusal") or {}).get("code"), r.get("value"), "|", (r.get("answer") or "")[:90].replace("\n"," "))
