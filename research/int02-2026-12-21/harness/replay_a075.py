import json
from harness import *
b = boot()
raw = json.load(open("/tmp/claude-1000/s/007712336179/scratchpad/wp11/int02_real.json"))["a075"]["raw_plan"]
print(raw)
plan = json.loads(raw); plan.pop("table"); plan["file"] = "Mercy_Valley_Ward_Statistics_2025.xlsx"; plan["table_index"] = 0
r = ask("a075", mode="oracle", plan=plan)
ref = r.get("refusal") or {}
print(r.get("table_status"), ref.get("code"), ref.get("message"), (r.get("answer") or "")[:300])
