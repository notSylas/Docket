"""NO-MODEL deterministic oracle replay of the 13 exposed cases (hand-written plans, real validator and engine). Any generation is blocked."""
import os
os.environ["ALPHA_GEN_LOG"] = "/tmp/claude-1000/s/260048111998/scratchpad/stage4/replay-ledger.jsonl"; os.environ["ALPHA_GEN_CAP"] = "0"
from harness import *
from oracles import ORACLE
out = {}
runs = [(q, q, None) for q in IDS] + [("a097_revised_wording", "a097", "What is the Larkspur Summit's revised total budget after the venue increase?")]
for tag, qid, qtext in runs:
    r = ask(qid, mode="oracle", plan=ORACLE.get(qid), question=qtext); r["tag"] = tag; out[tag] = r
    ref = r.get("refusal") or {}
    print(tag, "|", r.get("table_status"), "|", ref.get("code"), "|", (r.get("answer") or "")[:150].replace("\n", " / "), "|", r.get("answer_outcome"), "|", r.get("blocked_generation") or r.get("error") or "", flush=True)
json.dump(out, open(os.environ["S4_OUT"], "w"), indent=1, default=str)
